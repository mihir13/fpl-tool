"""Availability log: every change to a player's status / chance of playing / news text, plus the current flags."""
from __future__ import annotations

from datetime import datetime, timezone

STATUS = {"a": "Available", "d": "Doubtful", "i": "Injured", "s": "Suspended", "u": "Unavailable", "n": "Not in squad"}


def _sig(e: dict):
    return (e.get("status", "a"), e.get("chance_of_playing_next_round"), e.get("news") or "")


def record_changes(conn, old_boot: dict | None, new_boot: dict, ts: str | None = None) -> int:
    if not old_boot:
        return 0
    ts = ts or datetime.now(timezone.utc).isoformat(timespec="seconds")
    old = {e["id"]: e for e in old_boot["elements"]}
    rows = []
    for e in new_boot["elements"]:
        o = old.get(e["id"])
        if o is not None and _sig(o) != _sig(e):
            rows.append((e["id"], ts, e.get("status", "a"), e.get("chance_of_playing_next_round"), e.get("news") or "",
                         o.get("status", "a"), o.get("chance_of_playing_next_round")))
    conn.executemany("INSERT OR IGNORE INTO news_log VALUES (?,?,?,?,?,?,?)", rows)
    conn.commit()
    return len(rows)


def _severity(status, chance):
    return "red" if status in ("i", "s", "u") or (chance is not None and chance <= 25) else \
        "amber" if status == "d" or (chance is not None and chance < 100) else "green"


def build(conn, boot: dict, squad_ids: set[int] | None = None, limit: int = 80) -> dict:
    players = {e["id"]: e for e in boot["elements"]}
    teams = {t["id"]: t["short_name"] for t in boot["teams"]}
    squad_ids = squad_ids or set()

    def who(pid):
        p = players[pid]
        return {"id": pid, "name": p["web_name"], "team": teams[p["team"]], "mine": pid in squad_ids,
                "owned": float(p.get("selected_by_percent") or 0)}

    log = []
    for el, ts, st, ch, nw, ost, och in conn.execute(
            "SELECT element, ts, status, chance, news, old_status, old_chance FROM news_log "
            "ORDER BY ts DESC, element LIMIT ?", (limit,)):
        if el in players:
            log.append({**who(el), "ts": ts, "status": st, "status_label": STATUS.get(st, st), "chance": ch,
                        "news": nw, "old_status": ost, "old_chance": och, "severity": _severity(st, ch)})
    current = []
    for pid, p in players.items():
        st, ch = p.get("status", "a"), p.get("chance_of_playing_next_round")
        if (st != "a" or (ch is not None and ch < 100)) and (pid in squad_ids or float(p.get("selected_by_percent") or 0) >= 3):
            current.append({**who(pid), "status": st, "status_label": STATUS.get(st, st), "chance": ch,
                            "news": p.get("news") or "", "severity": _severity(st, ch),
                            "news_added": p.get("news_added")})
    current.sort(key=lambda r: (not r["mine"], r["severity"] != "red", -r["owned"]))
    return {"log": log, "current": current}

"""Price tracking: FPL's own price-change progress/projections, a log of real changes we observe, and flags
other pages use to show which players are about to rise or fall.

FPL publishes, per player, `price_change_percent` (signed progress to the next change: +100 = rise, -100 = fall),
a 3-day projection (`price_change_projections`, offset 0 = tonight) and the price-change deadlines.
"""
from __future__ import annotations

from datetime import datetime, timezone

from . import recommend
from .squad import load_squad

POS = ["", "GK", "DEF", "MID", "FWD"]


def _f(x, default=0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def flag(el: dict) -> dict:
    """{'pct', 'dir': rise|fall|None, 'eta': offset (0=next window)|None, 'lik'}. Offset -1 means already past 100%."""
    pct = _f(el.get("price_change_percent"))
    proj = el.get("price_change_projections") or []
    direction, eta = None, None
    for p in [{"offset": -1, "projected_percent": pct}] + proj:
        v = _f(p["projected_percent"])
        if v >= 100:
            direction, eta = "rise", max(p["offset"], 0)
            break
        if v <= -100:
            direction, eta = "fall", max(p["offset"], 0)
            break
    lik = proj[0]["likelihood"] if proj else 0
    return {"pct": pct, "dir": direction, "eta": eta, "lik": lik}


def expected(el: dict) -> float | None:
    """His price after the change that is due (FPL moves a price £0.1m at a time); None when none is due."""
    step = {"rise": 1, "fall": -1}.get(flag(el)["dir"])
    return (el["now_cost"] + step) / 10 if step else None


def record_changes(conn, old_boot: dict | None, new_boot: dict, ts: str | None = None) -> int:
    """Log every player whose price differs between two bootstrap snapshots."""
    if not old_boot:
        return 0
    ts = ts or datetime.now(timezone.utc).isoformat(timespec="seconds")
    old = {e["id"]: e["now_cost"] for e in old_boot["elements"]}
    rows = [(e["id"], ts, old[e["id"]], e["now_cost"]) for e in new_boot["elements"]
            if e["id"] in old and old[e["id"]] != e["now_cost"]]
    conn.executemany("INSERT OR IGNORE INTO price_changes VALUES (?,?,?,?)", rows)
    conn.commit()
    return len(rows)


def recent_changes(conn, limit=60):
    return conn.execute("SELECT element, ts, old, new FROM price_changes ORDER BY ts DESC, element LIMIT ?",
                        (limit,)).fetchall()


def history(conn, boot: dict, element: int) -> dict:
    el = next((e for e in boot["elements"] if e["id"] == element), None)
    if not el:
        raise ValueError("unknown player")
    start = el["now_cost"] - el["cost_change_start"]
    log = conn.execute("SELECT ts, old, new FROM price_changes WHERE element=? ORDER BY ts", (element,)).fetchall()
    pts = [{"ts": None, "cost": start / 10, "label": "season start"}]
    first_known = log[0][1] / 10 if log else el["now_cost"] / 10
    if abs(first_known - start / 10) > 1e-9:
        pts.append({"ts": None, "cost": first_known, "label": "when tracking began"})
    pts += [{"ts": ts, "cost": new / 10, "label": "change"} for ts, _, new in log]
    if not log or abs(pts[-1]["cost"] - el["now_cost"] / 10) > 1e-9:
        pts.append({"ts": None, "cost": el["now_cost"] / 10, "label": "now"})
    # price at every gameweek so far (FPL records the price on each match row; blanks carry the last price forward)
    from . import db
    from .squad import gw_context
    cur, _ = gw_context(boot["events"])
    summ = db.latest_snapshot(conn, "element_summary", element) or {}
    val = {}
    for h in summ.get("history", []):
        if h.get("value") is not None:
            val[h["round"]] = h["value"]        # last row wins for double gameweeks
    by_gw, last = [], start
    for g in range(1, max(cur, 1) + 1):
        last = val.get(g, last)
        by_gw.append({"gw": g, "cost": last / 10})
    if by_gw:
        by_gw[-1]["cost"] = el["now_cost"] / 10
    return {"id": element, "name": el["web_name"], "now": el["now_cost"] / 10, "start": start / 10,
            "by_gw": by_gw, "points": pts, "tracked_changes": len(log), **flag(el)}


def _row(el, teams, sc=None, extra=None):
    fl = flag(el)
    r = {"id": el["id"], "name": el["web_name"], "team": teams[el["team"]], "pos": POS[el["element_type"]],
         "price": el["now_cost"] / 10, "expected": expected(el), "season_delta": el["cost_change_start"] / 10,
         "gw_delta": el["cost_change_event"] / 10, "selected": el.get("selected_by_percent"),
         "net_in": el.get("transfers_in_event", 0) - el.get("transfers_out_event", 0),
         "proj": [{"offset": p["offset"], "pct": _f(p["projected_percent"])} for p in el.get("price_change_projections", [])],
         "status": el.get("status", "a"), "news": el.get("news") or "", **fl}
    if sc is not None:
        r["xp5"] = round(sc.total, 1)
    if extra:
        r.update(extra)
    return r


def build(conn_data, conn, client, team_id: int | None) -> dict:
    boot, fixtures, summaries, ready_gw = conn_data
    from .squad import gw_context
    cur, nxt = gw_context(boot["events"])
    teams = {t["id"]: t["short_name"] for t in boot["teams"]}
    by_id = {e["id"]: e for e in boot["elements"]}
    scores = recommend.score_players(boot, fixtures, summaries, ready_gw, nxt, 5)
    cfg = boot.get("game_config") or {}
    now = datetime.now(timezone.utc)
    deadlines = [d for d in (cfg.get("settings", {}).get("price_change_deadlines") or [])
                 if datetime.fromisoformat(d.replace("Z", "+00:00")) > now]

    squad_rows = []
    if team_id:
        sq = load_squad(client, team_id, boot)
        for pk in sq.picks:
            el = by_id[pk.element]
            squad_rows.append(_row(el, teams, scores[pk.element], {"sell": pk.sell_price / 10}))
    sel = lambda e: e.get("status") != "u" and not e.get("removed")
    allrows = [_row(e, teams, scores[e["id"]]) for e in boot["elements"] if sel(e) and (_f(e["selected_by_percent"]) >= 0.5)]
    risers = sorted([r for r in allrows if r["dir"] == "rise"], key=lambda r: (r["eta"], -r["pct"]))
    fallers = sorted([r for r in allrows if r["dir"] == "fall"], key=lambda r: (r["eta"], r["pct"]))
    rising = sorted([r for r in allrows if r["dir"] is None and r["pct"] >= 50], key=lambda r: -r["pct"])[:25]
    falling = sorted([r for r in allrows if r["dir"] is None and r["pct"] <= -50], key=lambda r: r["pct"])[:25]
    log = [{"id": e, "name": by_id[e]["web_name"] if e in by_id else f"#{e}", "team": teams.get(by_id[e]["team"], "") if e in by_id else "",
            "ts": ts, "old": o / 10, "new": n / 10} for e, ts, o, n in recent_changes(conn)]
    seasonal = sorted(allrows, key=lambda r: r["season_delta"])
    return {"updated": cfg.get("status", {}).get("price_change_last_updated"),
            "next_window": deadlines[0] if deadlines else None, "windows": deadlines,
            "squad": sorted(squad_rows, key=lambda r: (r["dir"] is None, r["eta"] if r["eta"] is not None else 9, -abs(r["pct"]))),
            "risers": risers[:30], "fallers": fallers[:30], "rising_soon": rising, "falling_soon": falling,
            "log": log, "season_up": seasonal[::-1][:12], "season_down": seasonal[:12],
            "tracking_since": (conn.execute("SELECT MIN(ts) FROM price_changes").fetchone() or [None])[0]}

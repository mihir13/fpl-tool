"""Phone alerts through ntfy (https://ntfy.sh), off until you switch them on in Settings.

Runs after each half-hourly price refresh and sends two things: a change in the fitness of a player in your side, and a reminder
3 hours and 1 hour before the deadline if something on your checklist is not ticked. A message holds player names and the
deadline only: never your name, team id or this server's address.
"""
from __future__ import annotations

import logging
import re
import secrets
from datetime import datetime, timezone

import requests

from . import config, db, myteam, squad as squadmod

log = logging.getLogger(__name__)
KEY = "alerts"
SERVER = "https://ntfy.sh"
URL = re.compile(r"(https?://[^/\s]+)/([A-Za-z0-9_-]{1,64})")
REMIND = ((1, "1 hour"), (3, "3 hours"))
LABEL = {"transfers": "transfers", "captain": "captain", "bench": "bench order", "chip": "chip"}


def new_url() -> str:
    """A private channel: anyone who knows the name can read it, so it is long and random."""
    return f"{SERVER}/dugout-{secrets.token_hex(10)}"


def enable(conn, url: str | None = None, now: datetime | None = None) -> dict:
    url = (url or "").strip() or new_url()
    if not URL.fullmatch(url):
        raise ValueError("The channel must look like https://ntfy.sh/your-channel-name")
    s = {"url": url, "since": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"), "sent": []}
    db.set_meta(conn, KEY, s)
    return s


def send(url: str, title: str, message: str, urgent: bool = False) -> None:
    server, topic = URL.fullmatch(url).groups()
    requests.post(server, json={"topic": topic, "title": title, "message": message, "tags": ["soccer"],
                                "priority": 4 if urgent else 3}, timeout=15).raise_for_status()


def _left(hours: float) -> str:
    m = max(int(hours * 60), 0)
    return f"{m // 1440}d {m % 1440 // 60}h" if m >= 1440 else f"{m // 60}h {m % 60}m" if m >= 60 else f"{m}m"


def _fitness(status: str, chance, news: str) -> str:
    if status == "a" and chance in (None, 100):
        return "available again"
    said = "suspended" if status == "s" else "out" if chance == 0 or (chance is None and status in ("i", "u", "n")) else \
        f"{chance}% to play" if chance is not None else "doubtful"
    return f"{said} ({news})" if news else said


def due(conn, boot: dict, squad, state: dict, saved: dict, now: datetime) -> tuple[list[tuple], dict]:
    """([(title, message, urgent)], the record to save once they are sent)."""
    players = {e["id"]: e for e in boot["elements"]}
    gw = squad.next_gw
    end = next(e["deadline_time"] for e in boot["events"] if e["id"] == gw)
    hours = (datetime.fromisoformat(end.replace("Z", "+00:00")) - now).total_seconds() / 3600
    out, new = [], {**saved, "sent": [k for k in saved.get("sent", []) if k.startswith(f"{gw}:")]}
    mine, latest = myteam.fielded(squad, state, players), {}
    for el, ts, st, ch, nw, ost, och in conn.execute(
            "SELECT element, ts, status, chance, news, old_status, old_chance FROM news_log WHERE ts>? ORDER BY ts", (saved["since"],)):
        new["since"] = max(new["since"], ts)
        first = latest[el][3:] if el in latest else (ost, och)
        latest[el] = (st, ch, nw, *first)
    rows = [(players[el]["web_name"], _fitness(st, ch, nw)) for el, (st, ch, nw, ost, och) in latest.items()
            if el in mine and (st, ch if ch is not None else 100 * (st == "a")) != (ost, och if och is not None else 100 * (ost == "a"))]
    if rows and hours > 0:
        title = f"{rows[0][0]}: {rows[0][1].split(' (')[0]}" if len(rows) == 1 else f"Team news: {len(rows)} of your players"
        out.append((title, "\n".join(f"{n}: {t}" for n, t in rows) + f"\nGW{gw} deadline in {_left(hours)}.", hours <= 24))
    todo = [LABEL[k] for k in myteam.ITEMS if k not in myteam.checks(state, gw)["done"]]
    for limit, _name in REMIND:
        if 0 < hours <= limit:
            keys = {f"{gw}:{n}" for n, _ in REMIND if n >= limit}               # a late start sends the nearest reminder only
            if f"{gw}:{limit}" not in new["sent"]:
                new["sent"] = sorted(set(new["sent"]) | keys)
                if todo:
                    out.append((f"GW{gw} deadline in {_left(hours)}", "Not ticked off yet: " + ", ".join(todo) + ".", True))
            break
    return out, new


def run(conn, client, now: datetime | None = None) -> int:
    """Send whatever is due. Returns how many messages went out; anything that fails is tried again next time."""
    saved = db.get_meta(conn, KEY)
    if not saved or not str(config.TEAM_ID or "").isdigit():
        return 0
    boot, tid = db.latest_snapshot(conn, "bootstrap"), int(config.TEAM_ID)
    ov = db.get_meta(conn, "overrides", {}) or {}
    squadmod.OVERRIDES.update(bank=ov.get("bank"), ft=ov.get("ft"), made=db.get_meta(conn, "made"))
    squad = squadmod.load_squad(client, tid, boot)
    messages, new = due(conn, boot, squad, db.get_meta(conn, f"state:{tid}") or {}, saved, now or datetime.now(timezone.utc))
    for m in messages:
        send(saved["url"], *m)
    now_saved = db.get_meta(conn, KEY)
    if now_saved and now_saved["url"] == saved["url"]:                           # not switched off or moved meanwhile
        db.set_meta(conn, KEY, new)
    return len(messages)

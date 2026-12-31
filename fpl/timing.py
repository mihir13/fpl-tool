"""Act now or wait? A transfer cannot be undone, so by default it waits for the last team news. It is only worth making early when
a price change due before the deadline would put it out of reach. Everything here is read from FPL: the deadline, its published
price-change times and progress, and the matches still to be played.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from . import prices

NEWS = timedelta(minutes=90)          # how long before the deadline to act: most news is out, and there is time to change your mind
MATCH = timedelta(hours=2, minutes=30)


def _time(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _names(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def windows(boot: dict, now: datetime, end: datetime) -> int:
    """Price changes FPL has scheduled before the deadline; one a night where it does not say."""
    due = ((boot.get("game_config") or {}).get("settings") or {}).get("price_change_deadlines")
    if due:
        return sum(now < _time(d) < end for d in due)
    return max((end.date() - now.date()).days, 0)


def when(boot: dict, fixtures: list[dict], moves: list[dict], side: set[int], spare: int, gw: int, now: datetime | None = None) -> dict:
    """{"act": "now" | "wait" | "past", "at": when to act, "why": [text]} for the transfers in `moves` ({"out", "in"}).
    side: the fifteen you will field. spare: tenths of £m left once the moves are made at today's prices."""
    now = now or datetime.now(timezone.utc)
    end = _time(next(e["deadline_time"] for e in boot["events"] if e["id"] == gw))
    if now >= end:
        return {"act": "past", "at": None, "why": []}
    players = {e["id"]: e for e in boot["elements"]}
    n = windows(boot, now, end)
    soon = lambda pid, way: (f := prices.flag(players[pid]))["dir"] == way and f["eta"] is not None and f["eta"] < n
    name = lambda pid: players[pid]["web_name"]
    dearer = [name(m["in"]) for m in moves if soon(m["in"], "rise")]
    cheaper = [name(m["out"]) for m in moves if soon(m["out"], "fall")]
    risk = len(dearer) + len(cheaper)                                   # £0.1m each at most
    why = []
    if risk:
        said = " and ".join(([f"{_names(dearer)} may rise"] if dearer else []) + ([f"{_names(cheaper)} may fall"] if cheaper else []))
        money = f"£{max(spare, 0) / 10:.1f}m spare"
        if risk > spare and end - now > NEWS:
            return {"act": "now", "at": now.isoformat(timespec="seconds"),
                    "why": [f"{said} before the deadline, and with {money} that could put your plan out of reach."]}
        why.append(f"{said} before the deadline, but you have {money}, so your plan stays affordable.")
    if end - now <= NEWS:
        return {"act": "now", "at": now.isoformat(timespec="seconds"), "why": ["The deadline is close, and most team news is out."]}
    clubs = {players[i]["team"] for i in side if i in players}
    left = [_time(f["kickoff_time"]) for f in fixtures if f.get("event") is not None and f["event"] < gw and f.get("kickoff_time")
            and not (f.get("finished") or f.get("finished_provisional")) and {f["team_h"], f["team_a"]} & clubs and _time(f["kickoff_time"]) < end]
    if left:
        why.insert(0, "Some of your players still have a match before then.")
    at = max([end - NEWS] + [k + MATCH for k in left if k + MATCH < end])
    if moves:
        why.append("A transfer cannot be undone, and team news keeps coming until then.")
    else:
        why.append("Check the team news again before you confirm.")
    return {"act": "wait", "at": at.isoformat(timespec="seconds"), "why": why}

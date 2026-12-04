"""Chip planning: availability by half-season plus rough per-chip value estimates for next GW."""
from __future__ import annotations

from . import rules

LABELS = {"wildcard": "Wildcard", "freehit": "Free Hit", "bboost": "Bench Boost", "3xc": "Triple Captain"}


def half_of(gw: int) -> int:
    return 2 if gw >= rules.SECOND_HALF_STARTS_GW else 1


def available_chips(chips_used: list[dict], gw: int) -> list[str]:
    used = {c["name"] for c in chips_used if half_of(c["event"]) == half_of(gw)}
    if any(c["name"] == "freehit" and c["event"] == gw - 1 for c in chips_used):
        used.add("freehit")          # official rule: no Free Hit in consecutive gameweeks (matters at GW19 -> GW20)
    return [c for c in rules.CHIPS if c not in used]


def evaluate(squad, scores, singles_gain: list[float], fixtures: list[dict]) -> list[dict]:
    """Rough 'what is each chip worth now' (points), to compare against waiting.

    wildcard  ~ sum of the 5 best distinct single-swap gains (ignores hits, so an upper bound)
    bboost    ~ expected points of the 4 bench slots next GW
    3xc       ~ expected points of the best captain next GW (extra multiple only)
    freehit   ~ flagged only when the next GW has blanks/doubles (worth planning around)
    """
    gw = squad.next_gw
    avail = set(available_chips(squad.chips_used, gw))
    bench = sum(scores[p.element].by_gw.get(gw, 0) for p in squad.picks[11:])
    cap = max((scores[p.element].by_gw.get(gw, 0) for p in squad.picks[:11]), default=0)
    counts: dict[int, int] = {}
    for f in fixtures:
        if f.get("event") == gw:
            for t in (f["team_h"], f["team_a"]):
                counts[t] = counts.get(t, 0) + 1
    irregular = [t for t, n in counts.items() if n != 1] or (
        [] if len(counts) >= 20 else ["blank"])  # fewer than 20 teams playing => blanks
    out = []
    for name in rules.CHIPS:
        val, note = None, ""
        if name == "wildcard":
            val = round(sum(sorted(singles_gain, reverse=True)[:5]), 1)
            note = "upper bound: sum of your top-5 swap gains over the horizon, ignoring hits"
        elif name == "bboost":
            val, note = round(bench, 1), "expected bench points next GW"
        elif name == "3xc":
            val, note = round(cap, 1), "extra points from tripling your best captain next GW"
        elif name == "freehit":
            note = "blank/double GW detected: consider planning a Free Hit" if irregular \
                else "no blank/double next GW; keep for later"
        out.append({"chip": name, "label": LABELS[name], "available": name in avail,
                    "value": val, "note": note})
    return out

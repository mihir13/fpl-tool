"""Which chips are available, by half-season."""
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

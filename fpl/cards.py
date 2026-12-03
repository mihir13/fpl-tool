"""Yellow-card suspension watch. Premier League rule (club league matches): five yellows by the club's 19th match = a one-match ban,
ten by the 32nd = two matches, fifteen by the last match = three. The count never resets, so a player on 4 before match 19 is one
caution from missing a gameweek. `played` = finished league fixtures of the player's club (a blank or double shifts it away from the GW number)."""
from __future__ import annotations

LIMITS = ((5, 19), (10, 32), (15, 38))     # (yellow cards, last club match that counts)


def played(fixtures: list[dict]) -> dict[int, int]:
    n: dict[int, int] = {}
    for f in fixtures:
        if f.get("finished") or f.get("finished_provisional"):
            for t in (f["team_h"], f["team_a"]):
                n[t] = n.get(t, 0) + 1
    return n


def of(el: dict, played_n: dict[int, int]) -> dict:
    """{'yc': season yellows, 'yc_to_ban': cards until the next ban or None, 'yc_target': that threshold, 'yc_left': club matches left to get there}"""
    y = int(el.get("yellow_cards") or 0)
    p = played_n.get(el["team"], 0)
    for target, last in LIMITS:
        if y < target and p < last:
            return {"yc": y, "yc_to_ban": target - y, "yc_target": target, "yc_left": last - p}
    return {"yc": y, "yc_to_ban": None, "yc_target": None, "yc_left": 0}

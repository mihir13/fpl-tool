"""The one place that turns "a set of players in a gameweek" into points. Everything that asks "what is this squad worth?"
(team score, strategies, chips, transfers, rank, home) calls these functions, so they cannot disagree.

Rules (FPL): best legal XI from the 15, captain = highest projected XI player scores double, Triple Captain triples,
Bench Boost counts the bench. Projections come from model.py via recommend.score_players (PlayerScore.by_gw).
"""
from __future__ import annotations

from .pitch import best_xi


def pool(players: dict, scores: dict, picks, gw: int) -> list[dict]:
    """picks: iterable of element ids (or a dict keyed by id). One row per player: id, pos, projected points in gw."""
    return [{"id": e, "pos": players[e]["element_type"], "xp": scores[e].by_gw.get(gw, 0.0)} for e in picks]


def lineup(players: dict, scores: dict, picks, gw: int, chip: str | None = None) -> dict:
    """Best selection and what every player counts for: weights[id] is 0 (bench), 1, 2 (captain) or 3 (triple captain)."""
    xi, bench = best_xi(pool(players, scores, picks, gw))
    cap = max(xi, key=lambda p: p["xp"])["id"] if xi else None
    w = {p["id"]: 0.0 for p in xi + bench}
    for p in xi:
        w[p["id"]] = 1.0
    if chip == "bboost":
        for p in bench:
            w[p["id"]] = 1.0
    if cap is not None:
        w[cap] = 3.0 if chip == "3xc" else 2.0
    xp = {p["id"]: p["xp"] for p in xi + bench}
    return {"xi": xi, "bench": bench, "captain": cap, "weights": w, "xp": sum(w[i] * xp[i] for i in w)}


CAPTAIN_CLOSE = 0.3        # projected points: closer than this is noise


def captain_of(players: dict, xi: list[dict]) -> int | None:
    """Who every page names as captain: the highest projection, or, when others are within CAPTAIN_CLOSE of it, the one most
    managers own. The points are level, and the popular captain costs you least against the field if they blank."""
    if not xi:
        return None
    best = max(p["xp"] for p in xi)
    near = [p for p in xi if p["xp"] > best - CAPTAIN_CLOSE]
    return max(near, key=lambda p: (float(players[p["id"]].get("selected_by_percent") or 0), p["xp"]))["id"]


def squad_xp(players: dict, scores: dict, picks, gw: int, chip: str | None = None) -> float:
    return lineup(players, scores, picks, gw, chip)["xp"]


def window_xp(players: dict, scores: dict, picks, gws: list[int], chip: str | None = None, chip_gw: int | None = None) -> float:
    """Total over a window of gameweeks; the chip (if any) applies only in chip_gw."""
    return sum(squad_xp(players, scores, picks, g, chip if g == chip_gw else None) for g in gws)

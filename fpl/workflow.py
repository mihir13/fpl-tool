"""Gameweek workflow: (1) best lineup from the current squad, (2) best transfer, (3) final team, with a 0-100 score.

Score (each part is explained to the user in the payload):
  Lineup 20        how close your picked XI + captain are to the best XI the same squad could field
  Squad 40         projected points over the next 5 GWs vs the best squad your budget could buy (Wildcard-style)
  Availability 20  starters who are injured / doubtful cost points
  Captain 10       your armband vs the best option in your XI
  Bench 10         bench players likely to play (cover for injuries and rotation)
"""
from __future__ import annotations

from . import optimiser
from .pitch import POS, best_xi, lineup_xp

SQUAD_FLOOR = 0.75        # a squad projecting 75% of the ideal one scores 0 on "Squad"


def _clamp(x: float) -> float:
    return max(0.0, min(1.0, x))


def _flag(p: dict) -> str | None:
    chance = p.get("chance_of_playing_next_round")
    if p.get("status") in ("i", "s", "u") or (chance is not None and chance <= 25):
        return "out"
    if p.get("status") == "d" or p.get("news") or (chance is not None and chance < 100):
        return "doubt"
    return None


def score_team(players, scores, picks: list[int], gw: int, horizon: list[int], ideal_xp: float,
               xi: list[int] | None = None, captain: int | None = None) -> dict:
    """picks: 15 ids. xi/captain: what is actually selected (None = the best possible selection)."""
    pool = [{"id": e, "pos": players[e]["element_type"], "xp": scores[e].by_gw.get(gw, 0.0)} for e in picks]
    best_xi_, bench = best_xi(pool)
    best_total = sum(p["xp"] for p in best_xi_) + max((p["xp"] for p in best_xi_), default=0)
    xp_of = {p["id"]: p["xp"] for p in pool}
    if xi is None:
        sel, cap = [p["id"] for p in best_xi_], max(best_xi_, key=lambda p: p["xp"])["id"]
    else:
        sel, cap = xi, captain
    sel_total = sum(xp_of[e] for e in sel) + xp_of.get(cap, 0)
    lineup = 20 * _clamp(1 - (1 - sel_total / best_total) / 0.10) if best_total else 20
    best_cap = max((xp_of[e] for e in sel), default=0)
    captain_s = 10 * _clamp((xp_of.get(cap, 0) / best_cap - 0.6) / 0.4) if best_cap else 10
    horizon_xp = sum(lineup_xp([{"pos": players[e]["element_type"], "xp": scores[e].by_gw.get(g, 0.0)} for e in picks])
                     for g in horizon)
    squad = 40 * _clamp((horizon_xp / ideal_xp - SQUAD_FLOOR) / (1 - SQUAD_FLOOR)) if ideal_xp else 40
    flags = {e: _flag(players[e]) for e in picks}
    pen = sum(6 if flags[e] == "out" else 2 for e in sel if flags[e])
    avail = max(0.0, 20 - pen)
    bench_ids = [p["id"] for p in bench]
    bench_s = 10 * sum(1 for e in bench_ids if scores[e].p_play >= 0.6 and not flags[e]) / max(len(bench_ids), 1)
    parts = [("Lineup", lineup, 20, "Picked XI and captain vs the best XI from this squad"),
             ("Squad", squad, 40, f"{horizon_xp:.0f} projected pts over {len(horizon)} GWs vs {ideal_xp:.0f} for the ideal squad"),
             ("Availability", avail, 20, f"{sum(1 for e in sel if flags[e])} starter(s) flagged"),
             ("Captain", captain_s, 10, "Armband vs your best option"),
             ("Bench", bench_s, 10, "Bench players likely to play")]
    return {"total": round(sum(p[1] for p in parts)), "xp_next": round(sel_total, 1), "xp_horizon": round(horizon_xp, 1),
            "parts": [{"name": n, "score": round(s, 1), "max": m, "note": note} for n, s, m, note in parts],
            "xi": sel, "bench": bench_ids, "captain": cap}


def build(boot, scores, squad, strat, gw: int) -> dict:
    players = {e["id"]: e for e in boot["elements"]}
    horizon = list(range(gw, strat["horizon"][1] + 1))
    picks0 = {p.element: p.sell_price for p in squad.picks}
    sol = optimiser.solve(players, scores, horizon, picks0, squad.bank)
    ideal = strat["base_xp"]
    if sol:
        ideal = max(ideal, sum(lineup_xp([{"pos": players[e]["element_type"], "xp": scores[e].by_gw.get(g, 0.0)}
                                          for e in sol["squad"]]) for g in horizon))
    picked_xi = [p.element for p in squad.picks if p.position <= 11]
    cap = next((p.element for p in squad.picks if p.is_captain), None)
    now = score_team(players, scores, [p.element for p in squad.picks], gw, horizon, ideal, picked_xi, cap)
    ideal_lineup = score_team(players, scores, [p.element for p in squad.picks], gw, horizon, ideal)

    top = next((s for s in strat["strategies"] if s["kind"] == "transfers"), None)
    moves = top["moves"] if top else []
    new_ids = (set(picks0) - {m["out"] for m in moves}) | {m["in"] for m in moves}
    final = score_team(players, scores, list(new_ids), gw, horizon, ideal)
    name = lambda e: players[e]["web_name"]
    pos = lambda e: POS[players[e]["element_type"]]
    card = lambda e, s: {"id": e, "name": name(e), "pos": pos(e), "xp": round(scores[e].by_gw.get(gw, 0.0), 1)}
    return {"gw": gw, "ideal_xp": round(ideal, 1), "score": now["total"],
            "stages": [
                {"id": "lineup", "title": "Best lineup, no transfers", "score": ideal_lineup["total"],
                 "xp": ideal_lineup["xp_next"], "xp_now": now["xp_next"], "gain": round(ideal_lineup["xp_next"] - now["xp_next"], 1),
                 "xi": ideal_lineup["xi"], "bench": ideal_lineup["bench"], "captain": ideal_lineup["captain"],
                 "changed": sorted(set(ideal_lineup["xi"]) ^ set(picked_xi)) != [] or ideal_lineup["captain"] != cap,
                 "players": {e: card(e, 0) for e in ideal_lineup["xi"] + ideal_lineup["bench"]}},
                {"id": "transfer", "title": "Best transfer", "label": top["label"] if top else "Roll", "moves": moves,
                 "gain": top["gain"] if top else 0.0, "hit": top["hit"] if top else 0, "why": top["why"] if top else "",
                 "apply": top["apply"] if top else None, "roll": not moves},
                {"id": "final", "title": "Final team", "score": final["total"], "xp": final["xp_next"],
                 "xi": final["xi"], "bench": final["bench"], "captain": final["captain"],
                 "players": {e: card(e, 0) for e in final["xi"] + final["bench"]}}],
            "score_parts": now["parts"], "final_parts": final["parts"], "score_final": final["total"]}

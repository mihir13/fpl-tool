"""Gameweek workflow: (1) best lineup from the current squad, (2) best transfer, (3) final team, with a 0-100 score.

Score = how close your team is to the best team you could have, using the projection model (fixtures, form,
xG/xGA, minutes, injuries, price moves are all inside the projected points):
    score = 100 x projected points of your best XI + captain / projected points of the best possible squad
The best possible squad is the optimiser's pick under your budget with no transfer limit. The headline is the
upcoming GW; the same ratio over the next 5 GWs is shown as the outlook.
"""
from __future__ import annotations

import json

from . import optimiser, planner, recommend, valuation
from .pitch import POS, best_xi
from .squad import gw_context, load_squad
from .squad import stamp as squad_stamp


def _xp(players, scores, picks, g, chip=None):
    return valuation.squad_xp(players, scores, picks, g, chip)


def score_team(players, scores, picks: list[int], gw: int, horizon: list[int], ideal_gw: float, ideal_h: float,
               ideal_ids: list[int], xi: list[int] | None = None, captain: int | None = None) -> dict:
    """picks: 15 ids. xi/captain: what is actually selected (None = the best possible selection)."""
    pool = [{"id": e, "pos": players[e]["element_type"], "xp": scores[e].by_gw.get(gw, 0.0)} for e in picks]
    best_xi_, bench = best_xi(pool)
    xp_of = {p["id"]: p["xp"] for p in pool}
    if xi is None:
        sel, cap = [p["id"] for p in best_xi_], max(best_xi_, key=lambda p: p["xp"])["id"]
    else:
        sel, cap = xi, captain
    xp_gw = sum(xp_of[e] for e in sel) + xp_of.get(cap, 0)
    xp_h = sum(_xp(players, scores, picks, g) for g in horizon)
    # where the points are lost: your lowest-projected players vs the best players you could have instead
    mine = sorted((e for e in picks if e not in ideal_ids), key=lambda e: scores[e].by_gw.get(gw, 0))
    theirs = sorted((e for e in ideal_ids if e not in picks), key=lambda e: -scores[e].by_gw.get(gw, 0))
    gaps = []
    for o in mine:
        i = next((e for e in theirs if players[e]["element_type"] == players[o]["element_type"]), None)
        if i is None:
            continue
        theirs.remove(i)
        d = scores[i].by_gw.get(gw, 0) - scores[o].by_gw.get(gw, 0)
        if d > 0.3:
            gaps.append({"out": o, "in": i, "out_name": players[o]["web_name"], "in_name": players[i]["web_name"],
                         "out_xp": round(scores[o].by_gw.get(gw, 0), 1), "in_xp": round(scores[i].by_gw.get(gw, 0), 1),
                         "gap": round(d, 1)})
    gaps.sort(key=lambda g: -g["gap"])
    return {"total": round(100 * min(1.0, xp_gw / ideal_gw)) if ideal_gw else 0,
            "outlook": round(100 * min(1.0, xp_h / ideal_h)) if ideal_h else 0,
            "xp_next": round(xp_gw, 1), "xp_horizon": round(xp_h, 1), "ideal_gw": round(ideal_gw, 1),
            "ideal_horizon": round(ideal_h, 1), "gaps": gaps[:5],
            "xi": sel, "bench": [p["id"] for p in bench], "captain": cap}


def build(boot, scores, squad, strat, gw: int) -> dict:
    players = {e["id"]: e for e in boot["elements"]}
    horizon = list(range(gw, strat["horizon"][1] + 1))
    picks0 = {p.element: p.sell_price for p in squad.picks}
    sol_gw = optimiser.solve(players, scores, [gw], picks0, squad.bank)
    sol_h = optimiser.solve(players, scores, horizon, picks0, squad.bank)
    mine = [p.element for p in squad.picks]
    ideal_ids = sol_gw["squad"] if sol_gw else mine
    ideal_gw = max(_xp(players, scores, ideal_ids, gw), _xp(players, scores, mine, gw))
    ideal_h = max(sum(_xp(players, scores, (sol_h or {"squad": mine})["squad"], g) for g in horizon),
                  sum(_xp(players, scores, mine, g) for g in horizon))
    picked_xi = [p.element for p in squad.picks if p.position <= 11]
    cap = next((p.element for p in squad.picks if p.is_captain), None)
    S = lambda picks, xi=None, c=None: score_team(players, scores, picks, gw, horizon, ideal_gw, ideal_h, ideal_ids, xi, c)
    now, ideal_lineup = S(mine, picked_xi, cap), S(mine)
    top = next((s for s in strat["strategies"] if s["kind"] == "transfers"), None)
    moves = top["moves"] if top else []
    new_ids = (set(picks0) - {m["out"] for m in moves}) | {m["in"] for m in moves}
    final = S(list(new_ids))
    name = lambda e: players[e]["web_name"]
    pos = lambda e: POS[players[e]["element_type"]]
    card = lambda e, s: {"id": e, "name": name(e), "pos": pos(e), "xp": round(scores[e].by_gw.get(gw, 0.0), 1)}
    return {"gw": gw, "ideal_xp": round(ideal_gw, 1), "score": now["total"], "outlook": now["outlook"],
            "xp_now": now["xp_next"], "gaps": now["gaps"],
            "stages": [
                {"id": "lineup", "title": "Best lineup, no transfers", "score": ideal_lineup["total"],
                 "xp": ideal_lineup["xp_next"], "xp_now": now["xp_next"], "gain": round(ideal_lineup["xp_next"] - now["xp_next"], 1),
                 "xi": ideal_lineup["xi"], "bench": ideal_lineup["bench"], "captain": ideal_lineup["captain"],
                 "changed": sorted(set(ideal_lineup["xi"]) ^ set(picked_xi)) != [] or ideal_lineup["captain"] != cap,
                 "players": {e: card(e, 0) for e in ideal_lineup["xi"] + ideal_lineup["bench"]}},
                {"id": "transfer", "title": "Best transfer", "label": top["label"] if top else "Roll", "moves": moves,
                 "gain": top["gain"] if top else 0.0, "hit": top["hit"] if top else 0, "why": top["why"] if top else "",
                 "apply": top["apply"] if top else None, "roll": not moves},
                {"id": "final", "title": "Final team", "score": final["total"], "outlook": final["outlook"], "xp": final["xp_next"],
                 "xi": final["xi"], "bench": final["bench"], "captain": final["captain"],
                 "players": {e: card(e, 0) for e in final["xi"] + final["bench"]}}],
            "score_final": final["total"], "outlook_final": final["outlook"]}


_PLAN: dict = {}


def plan(conn_data, client, team_id: int, gw: int, transfers: list[dict], chips: list[dict]) -> dict:
    """Score for any planned gameweek: the squad before this GW's transfers (step 1) and after them (step 3)."""
    boot, fixtures, summaries, ready_gw = conn_data
    _cur, nxt = gw_context(boot["events"])
    if not nxt <= gw <= 38:
        raise ValueError(f"gw must be {nxt}-38")
    key = (team_id, gw, ready_gw, json.dumps([transfers, chips], sort_keys=True), recommend.projections_at(), squad_stamp())
    if key in _PLAN:
        return _PLAN[key]
    disk = None
    if recommend.PROJ["hold"]:       # real app: scores are saved next to the projections they came from
        d, disk, pk = recommend._disk(("wf",) + key)
        try:
            if disk.exists():
                _PLAN[key] = pk.loads(disk.read_bytes())
                return _PLAN[key]
        except Exception:
            pass
    players = {e["id"]: e for e in boot["elements"]}
    scores = recommend.score_players(boot, fixtures, summaries, ready_gw, nxt, 38 - nxt + 1)
    squad = load_squad(client, team_id, boot)
    states, ledger = planner.simulate(squad, players, transfers, nxt, chips)
    if gw > nxt:
        c = states[gw - 1]["carry"]
        before_p, bank0 = dict(c["picks"]), c["bank"]
    else:
        before_p, bank0 = {p.element: p.sell_price for p in squad.picks}, squad.bank
    after_p = states[gw]["picks"]
    horizon = list(range(gw, min(38, gw + 4) + 1))
    sol_gw = optimiser.solve(players, scores, [gw], before_p, bank0)
    sol_h = optimiser.solve(players, scores, horizon, before_p, bank0)
    ids_b, ids_a = list(before_p), list(after_p)
    ideal_ids = sol_gw["squad"] if sol_gw else ids_b
    ideal_gw = max(_xp(players, scores, ideal_ids, gw), _xp(players, scores, ids_b, gw), _xp(players, scores, ids_a, gw))
    ideal_h = max(sum(_xp(players, scores, (sol_h or {"squad": ids_b})["squad"], g) for g in horizon),
                  sum(_xp(players, scores, ids_b, g) for g in horizon), sum(_xp(players, scores, ids_a, g) for g in horizon))
    S = lambda ids: score_team(players, scores, ids, gw, horizon, ideal_gw, ideal_h, ideal_ids)
    b, a = S(ids_b), S(ids_a)
    out = {"proj_at": recommend.projections_at(), "gw": gw, "ideal_xp": round(ideal_gw, 1), "before": b, "after": a, "ledger": ledger[gw - nxt],
           "changed": ids_a != ids_b and set(ids_a) != set(ids_b)}
    if len(_PLAN) > 32:
        _PLAN.clear()
    _PLAN[key] = out
    if disk is not None:
        try:
            d.mkdir(parents=True, exist_ok=True)
            tmp = disk.with_suffix(".tmp")
            tmp.write_bytes(pk.dumps(out))
            tmp.replace(disk)
        except OSError:
            pass
    return out

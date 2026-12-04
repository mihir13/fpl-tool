"""Strategy engine: competing plans for one gameweek deadline, ranked by expected points.

For the chosen GW it builds, from the squad you would have at that deadline (current squad plus any plan
already made for earlier GWs):
  * Roll         - make no transfer, bank the free transfer
  * 1..4 transfers - the exact best k-transfer plan (mixed-integer optimiser), plus runner-up single swaps
  * Chips now    - Wildcard / Free Hit (optimal squad), Bench Boost, Triple Captain
and values each over a horizon of gameweeks as expected points of the best XI + captain, minus 4-point hits.
A small value is placed on free transfers you keep (FT_VALUE per banked transfer) so rolling is compared fairly,
and a chip played now is charged for the better window it would forfeit later in the half-season.
"""
from __future__ import annotations

import copy
import json
import logging
import time

from . import chips as chipmod, chipplan, optimiser, planner, prices, rank as rankmod, recommend, rules, tiers, valuation
from .squad import gw_context, load_squad
from .squad import stamp as squad_stamp

log = logging.getLogger(__name__)
FT_VALUE = 1.0          # points of value per free transfer still banked after the deadline
FUTURE_DISCOUNT = 0.85  # uncertainty haircut on a chip's best future window
HALF_END = {1: rules.SECOND_HALF_STARTS_GW - 1, 2: 38}


def _half_end(gw: int) -> int:
    return HALF_END[chipmod.half_of(gw)]


def _build(conn_data, client, team_id: int, gw: int | None = None, transfers: list[dict] | None = None,
          chips: list[dict] | None = None, horizon: int = 5, ft_value: float = FT_VALUE, risk: str = "balanced") -> dict:
    boot, fixtures, summaries, ready_gw = conn_data
    cur, nxt = gw_context(boot["events"])
    gw = gw or nxt
    if not nxt <= gw <= 38:
        raise ValueError(f"gw must be {nxt}-38")
    horizon = max(1, min(int(horizon), 10))
    players = {e["id"]: e for e in boot["elements"]}
    teams = {t["id"]: t["short_name"] for t in boot["teams"]}
    squad = load_squad(client, team_id, boot)
    if risk not in rankmod.GAMMA:
        raise ValueError(f"risk must be one of {', '.join(rankmod.MODES)}")
    real = recommend.score_players(boot, fixtures, summaries, ready_gw, nxt, 38 - nxt + 1)
    try:    # what the top-10k hold nudges every player's projection (see tiers.crowd_adjust); all modes, balanced included
        real, crowd = tiers.crowd_adjust(boot, real, sorted(next(iter(real.values())).by_gw)) if real else (real, None)
    except Exception:
        log.exception("crowd signal unavailable")
        crowd = None
    # risk mode: players are valued with a variance-vs-field term (rank.risk_adjust); real points are kept for reporting and rank
    try:
        ref = tiers.reference(boot) if risk != "balanced" else None
    except Exception:
        log.exception("top-manager reference unavailable; using overall ownership")
        ref = None
    scores = rankmod.risk_adjust(boot, real, risk, sorted(next(iter(real.values())).by_gw), ref) if real else real

    try:
        fl = tiers.flow(boot)
    except Exception:
        log.exception("top-10k flow unavailable")
        fl = None

    def top_view(moves) -> dict | None:
        """How an option sits against the top 10k: their holding of each player you bring in / sell, and how it moved this week."""
        if not fl or not moves:
            return None
        for m in moves:
            for k, e in (("in", m["in"]), ("out", m["out"])):
                m[k + "_top"] = round(fl["own"].get(e, 0.0) * 100)
                m[k + "_flow"] = round(fl["d1"].get(e, 0.0) * 100)
        a = sum(fl["own"].get(m["in"], 0.0) - fl["own"].get(m["out"], 0.0) for m in moves) / len(moves)
        f = sum(fl["d1"].get(m["in"], 0.0) - fl["d1"].get(m["out"], 0.0) for m in moves) / len(moves)
        tag = "With the top 10k" if a >= 0.15 or (a >= 0.05 and f >= 0.03) else "Against the top 10k" if a <= -0.15 else "Mixed vs the top 10k"
        return {"tag": tag, "hold": round(a * 100), "flow": round(f * 100)}

    prior_t = [t for t in (transfers or []) if int(t["gw"]) < gw]
    prior_c = [c for c in (chips or []) if int(c["gw"]) < gw]
    states, ledger = planner.simulate(squad, players, prior_t, nxt, prior_c)
    if gw > nxt:
        start = states[gw - 1]["carry"]
        picks0, bank0 = dict(start["picks"]), start["bank"]
    else:
        picks0, bank0 = {p.element: p.sell_price for p in squad.picks}, squad.bank
    ft = ledger[gw - nxt]["ft_before"]
    used = list(squad.chips_used) + [{"name": c["chip"], "event": int(c["gw"])} for c in prior_c]
    avail = chipmod.available_chips(used, gw)
    gws = list(range(gw, min(38, gw + horizon - 1) + 1))
    roll_ft_after = min(ft + 1, rules.MAX_BANKED_FREE_TRANSFERS)

    def value(picks, window=gws, chip=None, chip_gw=None):
        return valuation.window_xp(players, scores, picks, window, chip, chip_gw)

    base_val = value(picks0)

    def real_gain(moves, chip=None, window=None) -> float:
        ids = (set(picks0) - {m["out"] for m in moves}) | {m["in"] for m in moves}
        w = window or gws
        return (valuation.window_xp(players, real, ids, w, chip, gw if chip in ("bboost", "3xc") else None)
                - valuation.window_xp(players, real, picks0, w))

    def moves_between(new_ids) -> list[dict]:
        outs = sorted((e for e in picks0 if e not in new_ids), key=lambda e: (players[e]["element_type"], -picks0[e]))
        ins = sorted((e for e in new_ids if e not in picks0), key=lambda e: (players[e]["element_type"], -players[e]["now_cost"]))
        res = []
        for o, i in zip(outs, ins):
            assert players[o]["element_type"] == players[i]["element_type"]
            res.append({"out": o, "in": i, "out_name": players[o]["web_name"], "in_name": players[i]["web_name"],
                        "out_team": teams[players[o]["team"]], "in_team": teams[players[i]["team"]],
                        "pos": ["", "GK", "DEF", "MID", "FWD"][players[o]["element_type"]],
                        "sell": picks0[o] / 10, "price": players[i]["now_cost"] / 10,
                        "xp_out": round(sum(real[o].by_gw.get(g, 0) for g in gws), 1),
                        "xp_in": round(sum(real[i].by_gw.get(g, 0) for g in gws), 1),
                        "out_flag": prices.flag(players[o])["dir"], "in_flag": prices.flag(players[i])["dir"],
                        "out_eta": prices.flag(players[o])["eta"], "in_eta": prices.flag(players[i])["eta"]})
        return res

    def bank_after(moves) -> float:
        return (bank0 + sum(round(m["sell"] * 10) for m in moves) - sum(round(m["price"] * 10) for m in moves)) / 10

    def strat(sid, kind, label, moves, gain, hit, ft_after, chip=None, extra_score=0.0, why="", **kw):
        flex = round(ft_value * (ft_after - roll_ft_after), 2) if kind in ("roll", "transfers") or chip in ("wildcard", "freehit") else 0.0
        net = round(gain - hit, 2)
        extra_kw = {}
        if risk != "balanced":
            win = [gw] if chip in ("freehit", "bboost", "3xc") else None
            extra_kw["pts_score"] = round(real_gain(moves, chip, win) - hit + flex + extra_score, 2)
        return {**extra_kw, "top10k": top_view(moves), "id": sid, "kind": kind, "label": label, "chip": chip, "moves": moves, "n": len(moves),
                "gain": round(gain, 2), "hit": hit, "net": net, "ft_after": ft_after, "flex": flex,
                "bank_after": round(bank_after(moves), 1), "score": round(net + flex + extra_score, 2), "why": why,
                "apply": {"transfers": [{"gw": gw, "out": m["out"], "in": m["in"]} for m in moves],
                          "chips": [{"gw": gw, "chip": chip}] if chip else []}, **kw}

    # a chip planned for THIS gameweek changes what a good move is: rebuild the options around how that chip works
    chip_mode = next((c["chip"] for c in (chips or []) if int(c["gw"]) == gw), None)
    if chip_mode and chip_mode not in avail:
        chip_mode = None
    out: list[dict] = [strat("roll", "transfers", "Roll the transfer", [], 0.0, 0, roll_ft_after,
                             why=f"Bank it: {ft} FT now, {roll_ft_after} next week. Keeps flexibility for injuries and price moves.")]

    if not chip_mode:
        # exact best k transfers
        seen = {frozenset()}
        for k in range(1, 5):
            sol = optimiser.solve(players, scores, gws, picks0, bank0, max_changes=k)
            if not sol:
                continue
            mv = moves_between(set(sol["squad"]))
            key = frozenset((m["out"], m["in"]) for m in mv)
            if not mv or key in seen:
                continue
            seen.add(key)
            new_ids = (set(picks0) - {m["out"] for m in mv}) | {m["in"] for m in mv}
            gain = value(new_ids) - base_val
            n = len(mv)
            hit = rules.HIT_COST * max(0, n - ft)
            ft_after = min(max(ft - n, 0) + 1, rules.MAX_BANKED_FREE_TRANSFERS)
            out.append(strat(f"t{n}", "transfers", f"{n} transfer{'s' if n > 1 else ''}", mv, gain, hit, ft_after,
                             why=" · ".join(f"{m['out_name']} → {m['in_name']}" for m in mv)))

        # runner-up single swaps (enumerated), so there are alternatives to the optimiser's pick
        singles = []
        for o in picks0:
            po = players[o]
            budget = bank0 + picks0[o]
            counts: dict[int, int] = {}
            for e in picks0:
                if e != o:
                    counts[players[e]["team"]] = counts.get(players[e]["team"], 0) + 1
            cands = [e for e, p in players.items() if e not in picks0 and p["element_type"] == po["element_type"]
                     and p["now_cost"] <= budget and counts.get(p["team"], 0) < rules.MAX_PER_TEAM
                     and p.get("status") != "u" and scores[e].p_play >= 0.5]
            cands.sort(key=lambda e: -sum(scores[e].by_gw.get(g, 0) for g in gws))
            for e in cands[:20]:
                ids = (set(picks0) - {o}) | {e}
                g_ = value(ids) - base_val
                if g_ > 0:
                    singles.append((g_, o, e))
        singles.sort(reverse=True)
        added = 0
        for g_, o, e in singles:
            key = frozenset([(o, e)])
            if key in seen:
                continue
            seen.add(key)
            mv = moves_between((set(picks0) - {o}) | {e})
            hit = rules.HIT_COST * max(0, 1 - ft)
            out.append(strat(f"s{added + 1}", "transfers", "Alternative 1-transfer", mv, g_, hit,
                             min(max(ft - 1, 0) + 1, rules.MAX_BANKED_FREE_TRANSFERS),
                             why=f"{mv[0]['out_name']} → {mv[0]['in_name']}"))
            added += 1
            if added == 3:
                break

    # chips: value of each chip in every remaining GW of the half (current squad held fixed)
    half_end = _half_end(gw)
    timeline, solutions = chipplan.timeline(players, scores, avail, picks0, bank0, gw, half_end, horizon, value)

    best_transfer = max([s["score"] for s in out if s["kind"] == "transfers"] + [0.0])
    chip_rows = []
    for c in rules.CHIPS:
        if c not in avail:
            chip_rows.append({"chip": c, "label": chipmod.LABELS[c], "available": False, "values": []})
            continue
        vals = timeline[c]
        now = vals.get(gw, 0.0)
        later = {g: v for g, v in vals.items() if g > gw}
        best_g = max(vals, key=vals.get) if vals else None
        future = max(later.values(), default=0.0) * FUTURE_DISCOUNT
        edge = now - future - (best_transfer if c == "wildcard" else 0.0)
        verdict = "Use now" if edge > 1.0 and best_g == gw else (
            f"Wait for GW{best_g}" if best_g and best_g != gw else "Hold")
        chip_rows.append({"chip": c, "label": chipmod.LABELS[c], "available": True, "now": now, "edge": round(edge, 2),
                          "best_gw": best_g, "best_value": vals.get(best_g), "verdict": verdict,
                          "values": [{"gw": g, "value": v} for g, v in sorted(vals.items())]})
        if chip_mode:
            continue
        if c in ("bboost", "3xc"):
            window_note = (f"best window GW{best_g} (+{vals[best_g]:.1f})" if best_g else "")
            out.append(strat(f"chip-{c}", "chip", f"{chipmod.LABELS[c]} now", [], now, 0, roll_ft_after, chip=c,
                             extra_score=-future, wait_cost=round(future, 2), why=f"+{now:.1f} this GW · {window_note}",
                             chip_window={"best_gw": best_g, "best_value": vals.get(best_g)}))
        else:
            sq = solutions.get((c, gw))
            if sq is None:
                continue
            mv = moves_between(set(sq))
            win_gain = now
            extra = -future - (best_transfer if c == "wildcard" else 0.0)
            out.append(strat(f"chip-{c}", "chip", f"{chipmod.LABELS[c]} now", mv, win_gain, 0, ft,
                             chip=c, extra_score=extra, wait_cost=round(-extra, 2),
                             why=(f"+{now:.1f} over GW{gws[0]}–{gws[-1]}" if c == "wildcard" else f"+{now:.1f} this GW only (squad reverts)")
                             + (f" · best window GW{best_g} (+{vals[best_g]:.1f})" if best_g else ""),
                             chip_window={"best_gw": best_g, "best_value": vals.get(best_g)}))

    if chip_mode:
        cm = chip_mode
        vals = timeline.get(cm, {})
        best_g = max(vals, key=vals.get) if vals else None
        future = max((v for g, v in vals.items() if g > gw), default=0.0) * FUTURE_DISCOUNT
        cw = {"best_gw": best_g, "best_value": vals.get(best_g)}
        if cm == "wildcard":
            gws = list(range(gw, min(38, gw + 7) + 1))          # a Wildcard squad stays: judge it over a longer run
        win = gws if cm == "wildcard" else [gw]
        chip_kw = (cm, gw) if cm in ("bboost", "3xc") else (None, None)
        base_w = value(picks0, win)
        seen_c: set = set()
        out.append(strat("roll", "transfers", "Roll the transfer", [], 0.0, 0, roll_ft_after))   # reference for places only

        def add_opt(sid, label, squad_ids, why):
            mv = moves_between(set(squad_ids)) if squad_ids is not None else []
            key = frozenset((m["out"], m["in"]) for m in mv)
            if key in seen_c:
                return
            seen_c.add(key)
            ids = (set(picks0) - {m["out"] for m in mv}) | {m["in"] for m in mv}
            g_ = value(ids, win, *chip_kw) - base_w
            n = len(mv)
            if cm in ("wildcard", "freehit"):
                hit, fta, flex = 0, ft, 0.0     # no transfer is earned in a Wildcard / Free Hit week (strat prices that)
            else:
                hit = rules.HIT_COST * max(0, n - ft)
                fta = min(max(ft - n, 0) + 1, rules.MAX_BANKED_FREE_TRANSFERS)
                flex = ft_value * (fta - roll_ft_after)
            out.append(strat(sid, "chip", label, mv, g_, hit, fta, chip=cm, extra_score=-future + flex, chip_window=cw, wait_cost=round(future, 2),
                             why=why + (f" · best window GW{best_g} (+{vals[best_g]:.1f})" if best_g and best_g != gw else "")))

        if cm in ("wildcard", "freehit"):
            if cm == "wildcard":
                specs = [("Best squad for the next 3 GWs", list(range(gw, min(38, gw + 2) + 1)), None),
                         ("Best squad for the next 5 GWs", list(range(gw, min(38, gw + 4) + 1)), None),
                         ("Best squad for the next 8 GWs", list(range(gw, min(38, gw + 7) + 1)), None),
                         ("Lighter rebuild (up to 8 changes)", list(range(gw, min(38, gw + 4) + 1)), 8)]
            else:
                specs = [("Best one-week squad", [gw], None), ("Up to 8 changes", [gw], 8), ("Up to 5 changes", [gw], 5)]
            for n_, (lab, w, mc) in enumerate(specs):
                sol = solutions.get((cm, gw)) if (cm == "freehit" and mc is None) or (cm == "wildcard" and len(w) == horizon and mc is None) else None
                if sol is None:
                    r_ = optimiser.solve(players, scores, w, picks0, bank0, max_changes=mc)
                    sol = r_["squad"] if r_ else None
                if sol is not None:
                    add_opt(f"chip-{cm}-{n_}", f"{chipmod.LABELS[cm]} · {lab}", sol,
                            "Unlimited free transfers, no hit" + (": squad returns next week" if cm == "freehit" else ": the new squad stays"))
        else:
            kw = {"bench_gws": {gw}} if cm == "bboost" else {"triple_gws": {gw}}
            lu = valuation.lineup(players, scores, picks0, gw)
            add_opt(f"chip-{cm}-0", f"{chipmod.LABELS[cm]} · no transfers", None,
                    f"+{sum(p['xp'] for p in lu['bench']):.1f} bench points count" if cm == "bboost"
                    else f"Captain {players[lu['captain']]['web_name']} scores triple")
            for k in range(1, 4):
                r_ = optimiser.solve(players, scores, gws, picks0, bank0, max_changes=k, **kw)
                if r_:
                    mv_ = moves_between(set(r_["squad"]))
                    add_opt(f"chip-{cm}-{k}", f"{chipmod.LABELS[cm]} + {len(mv_)} transfer{'s' if len(mv_) != 1 else ''}", r_["squad"],
                            " · ".join(f"{m['out_name']} → {m['in_name']}" for m in mv_))

    out.sort(key=lambda s: -s["score"])
    field = None
    try:   # rank layer: re-order by expected overall rank (see rank.py); falls back to points if the field model is unavailable
        field = rankmod.context(boot, summaries, client, team_id)
        rankmod.annotate(out, boot, real, field, picks0, valuation.window_xp(players, real, picks0, gws), gws, rankmod.cached_scale(boot, summaries), gw)
    except Exception:
        log.exception("rank layer failed; falling back to points order")
        field = None
        out.sort(key=lambda s: -s["score"])
    if chip_mode:
        out = [x for x in out if x["id"] != "roll"] or out
    top = out[0]
    rec = ("Roll the transfer" if top["id"] == "roll" else top["label"])
    for i, s in enumerate(out):
        s["rank"] = i + 1
    return {"gw": gw, "next_gw": nxt, "horizon": [gws[0], gws[-1]], "free_transfers": ft, "bank": bank0 / 10,
            "chips_available": avail, "chip_mode": chip_mode, "crowd": crowd, "elite_chips": tiers.chip_usage(), "base_xp": round(valuation.window_xp(players, real, picks0, gws), 1), "ft_value": ft_value,
            "risk": risk, "risk_reference": ({"tier": ref["cutoff"], "n_eff": ref["n_eff"], "weight": ref["weight"]} if ref else None), "recommendation": rec, "strategies": out, "chips": chip_rows,
            "prior_plan": {"transfers": prior_t, "chips": prior_c},
            "rank_model": ({"rank": field.rank, "ranks_per_point": round(field.ranks_per_point)} if field else None)}


_CACHE: dict = {}
TTL = 600      # seconds: the search costs ~4 s and its inputs (your squad, projections) move slowly


def clear_cache() -> None:
    _CACHE.clear()


def build(conn_data, client, team_id, gw=None, transfers=None, chips=None, horizon=5, risk="balanced", fresh=False) -> dict:
    """Cached front for the strategy search: same inputs within TTL seconds reuse the answer.
    Keyed on everything that changes it (team, plan, risk, horizon, data refresh, projection version)."""
    key = (team_id, gw or gw_context(conn_data[0]["events"])[1], json.dumps([transfers or [], chips or []], sort_keys=True), horizon, risk,
           conn_data[3], recommend.projections_at(), squad_stamp())
    hit = _CACHE.get(key)
    if hit and not fresh and time.time() - hit[0] < TTL:
        out = copy.deepcopy(hit[1])
        out["cached_age"] = int(time.time() - hit[0])
        return out
    out = _build(conn_data, client, team_id, gw, transfers, chips, horizon, risk=risk)
    if len(_CACHE) > 64:
        _CACHE.clear()
    _CACHE[key] = (time.time(), copy.deepcopy(out))
    out["cached_age"] = 0
    return out

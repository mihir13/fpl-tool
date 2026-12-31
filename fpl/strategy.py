"""Strategy engine: competing plans for one gameweek deadline, ranked by expected points.

For the chosen GW it builds, from the squad you would have at that deadline (current squad plus any plan
already made for earlier GWs):
  * Roll         - make no transfer, bank the free transfer
  * 1..4 transfers - the exact best k-transfer plan (mixed-integer optimiser), plus runner-up single swaps
  * Chips now    - Wildcard / Free Hit (optimal squad), Bench Boost, Triple Captain
and values each over a horizon of gameweeks as expected points of the best XI + captain, minus 4-point hits.
Transfer options (roll included) are not judged as if the squad then stood still: each one goes on to use the free
transfers it would earn in the later weeks of the window (optimiser.free_transfers_path). So a transfer, and above all a points hit, only
gets credit for what you could not have had for free a week or two later.
A small value is placed on free transfers you still hold at the end (FT_VALUE each), and a chip played now is charged
for the better window it would forfeit later in the half-season.
"""
from __future__ import annotations

import copy
import json
import logging
import time

from . import chips as chipmod, chipplan, decide, optimiser, planner, prices, rank as rankmod, recommend, rules, tiers, valuation
from .squad import OVERRIDES, gw_context, load_squad
from .squad import stamp as squad_stamp

log = logging.getLogger(__name__)
FT_VALUE = 1.0          # points of value per free transfer still banked after the deadline
HIT_MARGIN = 2.0        # a hit must beat the best option that costs less by this much per extra transfer paid for: the cautious end of what past weeks
                        # support (scripts/hit_margin.py, GW5-12: projected gains arrived in full, 80% range 67%-137%)
FUTURE_DISCOUNT = 0.85  # uncertainty haircut on a chip's best future window
HALF_END = {1: rules.SECOND_HALF_STARTS_GW - 1, 2: 38}


def mark_thin_hits(options: list[dict], any_kind: bool = False) -> None:
    """Flag each points hit that does not clearly beat what could be had for less: no transfer, the free transfers,
    or a smaller hit that is itself worth taking. Judged on real points, whatever the risk mode adds to the score.
    Chip options only count as an alternative when the chip is already planned for this week (any_kind)."""
    pts = lambda x: x.get("pts_score", x["score"])
    worth = [(x["hit"], pts(x)) for x in options if not x["hit"] and (any_kind or x["kind"] != "chip")] or [(0, 0.0)]
    for x in sorted((x for x in options if x["hit"]), key=lambda x: x["hit"]):
        floor = max(v + HIT_MARGIN * (x["hit"] - h) / rules.HIT_COST for h, v in worth if h < x["hit"] or not h)
        x["thin"] = pts(x) < floor
        x["short"] = round(floor - pts(x), 1) if x["thin"] else 0.0     # how many more points it would need
        if not x["thin"]:
            worth.append((x["hit"], pts(x)))


def _half_end(gw: int) -> int:
    return HALF_END[chipmod.half_of(gw)]


def planned_weeks(conn_data, client, team_id: int, gw: int, available: list[str], chips: list[dict]) -> dict:
    """The Bench Boost and Free Hit weeks after `gw` that transfers should allow for: the week saved in your plan, otherwise
    the week the Planner gives the chip (unless your plan has another chip there). {chip: {"gw", "saved"}}."""
    _cur, nxt = gw_context(conn_data[0]["events"])
    stored = OVERRIDES.get("planned")
    mine = dict(stored["chips"]) if stored and stored["team"] == team_id else {}
    mine.update({c["chip"]: int(c["gw"]) for c in chips})
    mine = {c: g for c, g in mine.items() if g >= nxt}
    out, schedule = {}, None
    for chip in ("bboost", "freehit"):
        if chip not in available:
            continue
        if chip in mine:
            if mine[chip] > gw:
                out[chip] = {"gw": mine[chip], "saved": True}
            continue
        if schedule is None:
            try:
                schedule = decide.chip_plan(conn_data, client, team_id, nxt)["schedule"]
            except Exception:
                log.exception("chip plan unavailable; assuming no chip weeks ahead")
                schedule = []
        week = next((x["gw"] for x in schedule if x["chip"] == chip), None)
        if week is not None and week > gw and week not in mine.values():
            out[chip] = {"gw": week, "saved": False}
    return out


def planned_moves(team_id: int, gw: int, transfers: list[dict] | None, chips: list[dict] | None) -> dict:
    """{gw: [(out, in)]} for the transfers you have planned after `gw` (from the request, or else the saved plan). A Free Hit
    or Wildcard week is left out: those squads are not made with free transfers."""
    stored = OVERRIDES.get("planned")
    stored = stored if stored and stored["team"] == team_id else {}
    chip_at = {g: c for c, g in stored.get("chips", {}).items()}
    chip_at.update({int(c["gw"]): c["chip"] for c in chips or []})
    out: dict = {}
    for t in transfers or stored.get("transfers", []):       # an empty list and no list are the same request (and cache entry)
        g = int(t["gw"])
        if g > gw and chip_at.get(g) not in ("freehit", "wildcard"):
            out.setdefault(g, []).append((int(t["out"]), int(t["in"])))
    return out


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

    planned = planned_weeks(conn_data, client, team_id, gw, avail, chips or [])
    bench, free = planned.get("bboost"), planned.get("freehit")
    later_plan = planned_moves(team_id, gw, transfers, chips)
    bb_gw = bench["gw"] if bench else None
    bench_gws = {bb_gw} if bb_gw else frozenset()
    fh_gw = free["gw"] if free else None

    def kept(window) -> list[int]:
        """The weeks the squad you buy now actually plays: a Free Hit week fields a different one, then yours returns."""
        return [g for g in window if g != fh_gw]

    def squad_value(table, picks, g, chip=None) -> float:
        """One week's points from a squad you keep: nothing in the planned Free Hit week, all fifteen in the Bench Boost week."""
        if g == fh_gw:
            return 0.0
        return valuation.squad_xp(players, table, picks, g, chip or ("bboost" if g == bb_gw else None))

    def value(picks, window=gws, chip=None, chip_gw=None):
        return sum(squad_value(scores, picks, g, chip if g == chip_gw else None) for g in window)

    def plain_value(picks, window):             # the chip table judges each chip on its own
        return valuation.window_xp(players, scores, picks, window)

    base_val = value(picks0)

    def real_gain(moves, chip=None, window=None) -> float:
        ids = (set(picks0) - {m["out"] for m in moves}) | {m["in"] for m in moves}
        w = window or gws
        return (sum(squad_value(real, ids, g, chip if chip in ("bboost", "3xc") and g == gw else None) for g in w)
                - sum(squad_value(real, picks0, g) for g in w))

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

    def names(moves) -> str:
        if len(moves) <= 2:
            return " and ".join(f"{m['out_name']} → {m['in_name']}" for m in moves)
        return f"{len(moves)} transfers: " + ", ".join(m["in_name"] for m in moves)

    def bank_after(moves) -> float:
        return (bank0 + sum(round(m["sell"] * 10) for m in moves) - sum(round(m["price"] * 10) for m in moves)) / 10

    paths: dict = {}
    fh_paths: dict = {}

    def path(moves, ft_after):
        """The squad week by week after these moves now, then the free transfers in the rest of the window.
        Later moves are picked on real points in every risk mode: the mode shapes this week's choice, and a baseline
        chosen on other terms would flatter whatever is compared with it."""
        key = (tuple(gws), frozenset((m["out"], m["in"]) for m in moves), ft_after)
        if key not in paths:
            picks = {e: c for e, c in picks0.items() if e not in {m["out"] for m in moves}}
            picks.update({m["in"]: players[m["in"]]["now_cost"] for m in moves})
            squads, later, ft_end = optimiser.free_transfers_path(players, real, picks, round(bank_after(moves) * 10),
                                                                  kept(gws[1:]), ft_after, ft_value, bench_gws=bench_gws,
                                                                  fixed=later_plan)
            by_week, now = {}, set(picks)
            for g in gws:                      # no transfer is made or earned in a Free Hit week; the squad carries over
                now = by_week[g] = squads.get(g, now)
            paths[key] = (by_week, later, ft_end)
        return paths[key]

    def path_gain(mine, base, table, week_value=squad_value, now_chip=None) -> float:
        """now_chip: a Bench Boost or Triple Captain played this week on `mine` (the baseline plays none).
        Judged over the weeks the baseline covers: a Free Hit's own weeks stop at the end of its half of the season."""
        return sum(week_value(table, mine[g], g, now_chip if g == gws[0] else None) - week_value(table, base[g], g) for g in sorted(base))

    def strat(sid, kind, label, moves, gain, hit, ft_after, chip=None, extra_score=0.0, why="", **kw):
        flex = round(ft_value * (ft_after - roll_ft_after), 2) if kind in ("roll", "transfers") or chip in ("wildcard", "freehit") else 0.0
        future_kw, squads, roll_squads = {}, None, None
        in_chip_week = chip if chip == chip_mode and chip in ("bboost", "3xc") else None    # planned: transfers made now stay
        if chip == "freehit":     # against simply using your free transfers, this week and the ones around it
            v = chipplan.freehit_value(players, scores, picks0, bank0, gw, gw, _half_end(gw), ft,
                                       squad=(set(picks0) - {m["out"] for m in moves}) | {m["in"] for m in moves}, cache=fh_paths,
                                       fixed=later_plan)
            gain, flex = v["net"], 0.0      # already counts the free transfer the chip week does not earn
            squads = {**v["other"], gw: (set(picks0) - {m["out"] for m in moves}) | {m["in"] for m in moves}}
            roll_squads = v["base"]
            future_kw = {"later": v["moves"], "fh": {k: v[k] for k in ("week_gain", "ft_gap", "xi_new", "xi_short")},
                         "base_later": v["base_moves"]}
        elif kind in ("roll", "transfers") or chip == "wildcard" or in_chip_week:     # squads that stay, so both sides keep trading
            squads, later, ft_end = path(moves, ft_after)
            roll_squads, _, roll_end = path([], roll_ft_after)
            future_kw = {"gain_static": round(gain, 2), "later": later}
            gain = path_gain(squads, roll_squads, scores, now_chip=in_chip_week)
            flex = round(ft_value * (ft_end - roll_end), 2)
        net = round(gain - hit, 2)
        extra_kw = {}
        if risk != "balanced":
            win = [gw] if chip in ("bboost", "3xc") else None
            how = (lambda t, p, g, c=None: valuation.squad_xp(players, t, p, g, c)) if chip == "freehit" else squad_value    # playing it now: no later one
            pts = path_gain(squads, roll_squads, real, how, in_chip_week) if squads else real_gain(moves, chip, win)
            extra_kw["pts_score"] = round(pts - hit + flex + extra_score, 2)
        return {**extra_kw, **future_kw, "top10k": top_view(moves), "id": sid, "kind": kind, "label": label, "chip": chip, "moves": moves, "n": len(moves),
                "gain": round(gain, 2), "hit": hit, "net": net, "ft_after": ft_after, "flex": flex,
                "bank_after": round(bank_after(moves), 1), "score": round(net + flex + extra_score, 2), "why": why,
                "apply": {"transfers": [{"gw": gw, "out": m["out"], "in": m["in"]} for m in moves],
                          "chips": [{"gw": gw, "chip": chip}] if chip else []}, **kw}

    # a chip planned for THIS gameweek changes what a good move is: rebuild the options around how that chip works
    chip_mode = next((c["chip"] for c in (chips or []) if int(c["gw"]) == gw), None)
    if chip_mode and chip_mode not in avail:
        chip_mode = None
    roll_label = "Roll the transfer" if ft else "Make no transfer"
    out: list[dict] = [strat("roll", "transfers", roll_label, [], 0.0, 0, roll_ft_after,
                             why=f"{'Bank it' if ft else 'No hit'}: {ft} FT now, {roll_ft_after} next week. Keeps flexibility for injuries and price moves.")]

    def single_swaps() -> list[tuple]:
        """Every single swap that adds points, best first (enumerated, so there are alternatives to the optimiser's pick)."""
        found = []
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
            cands.sort(key=lambda e: -sum(scores[e].by_gw.get(g, 0) for g in kept(gws)))
            for e in cands[:20]:
                ids = (set(picks0) - {o}) | {e}
                g_ = value(ids) - base_val
                if g_ > 0:
                    found.append((g_, o, e))
        return sorted(found, reverse=True)

    if not chip_mode:
        # exact best k transfers
        seen = {frozenset()}
        for k in range(1, 5):
            sol = optimiser.solve(players, scores, kept(gws), picks0, bank0, max_changes=k, bench_gws=bench_gws)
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
            out.append(strat(f"t{n}", "transfers", names(mv), mv, gain, hit, ft_after,
                             why=" · ".join(f"{m['out_name']} → {m['in_name']}" for m in mv)))

        added = 0
        for g_, o, e in single_swaps():
            key = frozenset([(o, e)])
            if key in seen:
                continue
            seen.add(key)
            mv = moves_between((set(picks0) - {o}) | {e})
            hit = rules.HIT_COST * max(0, 1 - ft)
            out.append(strat(f"s{added + 1}", "transfers", names(mv), mv, g_, hit,
                             min(max(ft - 1, 0) + 1, rules.MAX_BANKED_FREE_TRANSFERS),
                             why=f"{mv[0]['out_name']} → {mv[0]['in_name']}"))
            added += 1
            if added == 3:
                break

    # chips: value of each chip in every remaining GW of the half (current squad held fixed)
    half_end = _half_end(gw)
    timeline, solutions = chipplan.timeline(players, scores, avail, picks0, bank0, gw, half_end, horizon, plain_value, ft)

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
            win_gain = now          # (a Free Hit is re-measured inside strat, from the squad itself)
            extra = -future - (best_transfer if c == "wildcard" else 0.0)
            out.append(strat(f"chip-{c}", "chip", f"{chipmod.LABELS[c]} now", mv, win_gain, 0, ft,
                             chip=c, extra_score=extra, wait_cost=round(-extra, 2),
                             why=(f"+{now:.1f} over GW{gws[0]}–{gws[-1]}" if c == "wildcard" else f"+{now:.1f} over using your free transfers (squad reverts)")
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
        out.append(strat("roll", "transfers", roll_label, [], 0.0, 0, roll_ft_after))   # reference for places only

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
                hit, fta = 0, ft                # no transfer is earned in a Wildcard / Free Hit week (strat prices that)
            else:
                hit = rules.HIT_COST * max(0, n - ft)
                fta = min(max(ft - n, 0) + 1, rules.MAX_BANKED_FREE_TRANSFERS)
            out.append(strat(sid, "chip", label, mv, g_, hit, fta, chip=cm, extra_score=-future, chip_window=cw, wait_cost=round(future, 2),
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
                reuse = mc is None and (cm == "freehit" or (len(w) == horizon and bb_gw not in w and fh_gw not in w))
                sol = solutions.get((cm, gw)) if reuse else None
                if sol is None:
                    r_ = optimiser.solve(players, scores, kept(w), picks0, bank0, max_changes=mc, bench_gws=bench_gws)
                    sol = r_["squad"] if r_ else None
                if sol is not None:
                    add_opt(f"chip-{cm}-{n_}", f"{chipmod.LABELS[cm]} · {lab}", sol,
                            "Unlimited free transfers, no hit" + (": squad returns next week" if cm == "freehit" else ": the new squad stays"))
        else:
            kw = {"bench_gws": {gw}} if cm == "bboost" else {"triple_gws": {gw}, "bench_gws": bench_gws}
            lu = valuation.lineup(players, scores, picks0, gw)
            add_opt(f"chip-{cm}-0", f"{chipmod.LABELS[cm]} · no transfers", None,
                    f"+{sum(p['xp'] for p in lu['bench']):.1f} bench points count" if cm == "bboost"
                    else f"Captain {players[lu['captain']]['web_name']} scores triple")
            for k in range(1, 4):
                r_ = optimiser.solve(players, scores, kept(gws), picks0, bank0, max_changes=k, **kw)
                if r_:
                    mv_ = moves_between(set(r_["squad"]))
                    add_opt(f"chip-{cm}-{k}", f"{chipmod.LABELS[cm]} · {names(mv_)}", r_["squad"],
                            " · ".join(f"{m['out_name']} → {m['in_name']}" for m in mv_))
            added = 0
            for _g, o, e in single_swaps():          # the same alternatives an ordinary week offers
                before = len(seen_c)
                add_opt(f"chip-{cm}-s{added + 1}", f"{chipmod.LABELS[cm]} · {names(moves_between((set(picks0) - {o}) | {e}))}", (set(picks0) - {o}) | {e},
                        f"{players[o]['web_name']} → {players[e]['web_name']}")
                added += len(seen_c) - before
                if added == 3:
                    break

    # the moves you have planned for this gameweek, scored on the same terms as every option above
    own = [(int(t["out"]), int(t["in"])) for t in transfers or [] if int(t["gw"]) == gw]
    if own and chip_mode not in ("wildcard", "freehit"):
        ids = set(picks0)
        for o, i in own:
            ids = ids - {o} | {i}
        mv = moves_between(ids) if len(ids) == len(picks0) and ids <= set(real) else []
        key = {(m["out"], m["in"]) for m in mv}
        same = next((x for x in out if x["moves"] and x["chip"] == chip_mode and {m["out"] for m in x["moves"]} == {o for o, _ in key}
                     and {m["in"] for m in x["moves"]} == {i for _, i in key}), None)
        if same:
            same["mine"] = True
        elif mv and bank_after(mv) >= 0:
            n = len(mv)
            kw_ = {}
            if chip_mode:
                kw_ = {"chip": chip_mode, "extra_score": -future, "chip_window": cw, "wait_cost": round(future, 2)}
            out.append(strat("plan", "chip" if chip_mode else "transfers", (f"{chipmod.LABELS[chip_mode]} · " if chip_mode else "") + names(mv), mv,
                             value(ids, [gw] if chip_mode else gws, chip_mode, gw if chip_mode else None) - value(picks0, [gw] if chip_mode else gws),
                             rules.HIT_COST * max(0, n - ft), min(max(ft - n, 0) + 1, rules.MAX_BANKED_FREE_TRANSFERS),
                             why=" · ".join(f"{m['out_name']} → {m['in_name']}" for m in mv), mine=True, **kw_))

    if chip_mode == "freehit":     # "not using the chip" means normal play: free transfers this week included
        base_later = next((x["base_later"] for x in out if x.get("base_later") is not None), None)
        for x in out:
            if x["id"] == "roll" and base_later is not None:
                x["later"] = base_later
    for x in out:
        x.pop("base_later", None)
    out.sort(key=lambda s: -s["score"])
    field = None
    try:   # rank layer: re-order by expected overall rank (see rank.py); falls back to points if the field model is unavailable
        field = rankmod.context(boot, summaries, client, team_id)
        rankmod.annotate(out, boot, real, field, picks0, valuation.window_xp(players, real, picks0, gws), gws, rankmod.cached_scale(boot, summaries), gw)
    except Exception:
        log.exception("rank layer failed; falling back to points order")
        field = None
        out.sort(key=lambda s: -s["score"])
    stay = "roll"                       # the option that makes no transfer
    if chip_mode:
        out = [x for x in out if x["id"] != "roll"] or out
        stay = f"chip-{chip_mode}-0"
    mark_thin_hits(out, any_kind=bool(chip_mode))
    if any(x["id"] == stay for x in out):   # a hit that only just comes out ahead is never advised: list it below making no move
        thin = [x for x in out if x.get("thin")]
        out = [x for x in out if not x.get("thin")]
        at = next(i for i, x in enumerate(out) if x["id"] == stay) + 1
        out[at:at] = thin
    if chip_mode == "freehit":      # a one-week squad is chosen to score the most that week
        out.sort(key=lambda s: -s["score"])
    top = out[0]
    rec = top["label"]
    for i, s in enumerate(out):
        s["rank"] = i + 1
    call = decide.advice({"strategies": out, "chip_mode": chip_mode})
    return {"advice": {"pick": call["pick"]["id"], "mine": call["mine"] and call["mine"]["id"], "gap": call["gap"], "better": call["better"]},
            "gw": gw, "next_gw": nxt, "horizon": [gws[0], gws[-1]], "bench_week": bench if bb_gw in gws[1:] else None, "freehit_week": free if fh_gw in gws[1:] else None, "free_transfers": ft, "bank": bank0 / 10,
            "chips_available": avail, "chip_mode": chip_mode, "crowd": crowd, "elite_chips": tiers.chip_usage(), "base_xp": round(valuation.window_xp(players, real, picks0, gws), 1), "ft_value": ft_value,
            "risk": risk, "risk_reference": ({"tier": ref["cutoff"], "n_eff": ref["n_eff"], "weight": ref["weight"]} if ref else None), "recommendation": rec, "strategies": out, "chips": chip_rows,
            "prior_plan": {"transfers": prior_t, "chips": prior_c},
            "planned_later": [{"gw": g, "out_name": players[o]["web_name"], "in_name": players[i]["web_name"]}
                              for g in sorted(later_plan) if g in gws for o, i in later_plan[g] if o in players and i in players],
            "rank_model": ({"rank": field.rank, "ranks_per_point": round(field.ranks_per_point)} if field else None)}


_CACHE: dict = {}
TTL = 600      # seconds: the search costs ~4 s and its inputs (your squad, projections) move slowly


def clear_cache() -> None:
    _CACHE.clear()


def build(conn_data, client, team_id, gw=None, transfers=None, chips=None, horizon=5, risk="balanced", fresh=False) -> dict:
    """Cached front for the strategy search: same inputs within TTL seconds reuse the answer.
    Keyed on everything that changes it (team, plan, risk, horizon, data refresh, projection version)."""
    nxt = gw_context(conn_data[0]["events"])[1]
    transfers, chips = planner.coming(transfers, nxt) or None, planner.coming(chips, nxt) or None
    key = (team_id, gw or nxt, json.dumps([transfers or [], chips or []], sort_keys=True), horizon, risk,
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

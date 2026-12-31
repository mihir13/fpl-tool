"""Monte Carlo rank: simulate the gameweeks ahead many times and read off what could happen to your rank.

One set of simulated player results is drawn once (from dist.py, tail-calibrated so hauls have backtest-true odds) and every option is
scored against the same draws. That makes the comparison fair: "Option A beats rolling in 71% of simulated futures, by +9k places
in a typical one, but loses 40k places in the worst tenth".

Per simulated future:
    my points     = sum over weeks of (weights of your chosen XI, captain, chip) x simulated player points  - hits
    field points  = sum over weeks of scale x ownership x simulated player points      (the average manager's squad)
    final rank    = N x (1 - Phi((your total - (field mean + field points)) / field spread))
Weights are fixed ahead of time from projections (no hindsight captain). The shrink on forecast edge (rank.EDGE_SHRINK) is applied
as one constant, the same for every option.
"""
from __future__ import annotations

import numpy as np
from scipy.stats import norm

from . import dist, model, rank, valuation

SIMS = 4000
_PMF: dict = {}
# Players on one team are not independent: a clean sheet lifts the keeper and every defender together, a goal-fest lifts the
# attackers. Measured on this season's matches (residual points vs each player's own mean): defender-defender 0.53, keeper-defender 0.65,
# attacker-attacker 0.11, outfield players on opposing sides -0.16. Modelled as a Gaussian copula with two shocks per team and
# gameweek: the team's goals scored (attack) and, through the opponent's, its goals conceded (defence). Marginals are unchanged.
LOAD_DEF = {1: 0.97, 2: 0.77, 3: 0.30, 4: 0.18}     # loading on "opponent did not score" by position
LOAD_ATT = {1: 0.0, 2: 0.08, 3: 0.28, 4: 0.30}      # loading on "own team scored"


def player_pmfs(boot, fixtures, summaries, as_of: int, pids, gws, stamp=None) -> dict:
    """{(pid, gw): pmf} for players with a fixture; cached per (as_of, stamp)."""
    ctx = None
    out = {}
    fx_by_gw: dict[int, dict[int, list]] = {g: {} for g in gws}
    for f in fixtures:
        g = f.get("event")
        if g in fx_by_gw:
            fx_by_gw[g].setdefault(f["team_h"], []).append((f["team_a"], True))
            fx_by_gw[g].setdefault(f["team_a"], []).append((f["team_h"], False))
    cache = _PMF.setdefault((as_of, stamp), {})
    models: dict = {}
    changed: dict = {}
    days = model.kickoff_days(fixtures, set(gws))
    for pid in pids:
        for g in gws:
            key = (pid, g)
            if key not in cache:
                if ctx is None:
                    ctx = model.Context(boot, fixtures, summaries, as_of, model.Params())
                    changed = model.next_models(ctx)
                el = ctx.players[pid]
                fl = fx_by_gw[g].get(el["team"], [])
                if not fl:
                    cache[key] = None
                    continue
                k = max(g - as_of, 0)
                pm = (changed.get(pid) if k == 0 else None) or models.get(pid) or models.setdefault(pid, model.PlayerModel(ctx, pid))
                av, _ = model.availability_factors(el, k, days.get((el["team"], g)))
                pos = el["element_type"]
                pmf = dist.combine([dist.fixture_pmf(pm, pm.fixture_components(ctx, pos, el["team"], opp, home, k), pos,
                                                     model.POS_KEY[pos], ctx.sc) for opp, home in fl])
                cache[key] = dist.calibrate(dist.with_availability(pmf, av))
            if cache[key] is not None:
                out[key] = cache[key]
    if len(_PMF) > 4:
        _PMF.pop(next(iter(_PMF)))
    return out


def draw(pmfs: dict, sims: int, seed: int = 7, info: dict | None = None) -> dict:
    """{(pid, gw): array of simulated points}; one shared set of futures (pmfs already tail-calibrated by dist.calibrate).
    info[(pid, gw)] = (position, team, opponent) switches on the team shocks; without it players are independent."""
    from scipy.special import ndtr
    rng = np.random.default_rng(seed)
    shock: dict = {}

    def G(team, gw):
        if (team, gw) not in shock:
            shock[(team, gw)] = rng.standard_normal(sims)
        return shock[(team, gw)]

    out = {}
    x = np.arange(dist.SIZE) - dist.OFF
    for key, pmf in pmfs.items():
        cdf = np.cumsum(pmf)
        cdf /= cdf[-1]
        if info and key in info:
            pos, team, opp = info[key]
            ld, la = LOAD_DEF[pos], LOAD_ATT[pos]
            z = la * G(team, key[1]) - ld * G(opp, key[1]) + np.sqrt(max(1 - ld * ld - la * la, 0.0)) * rng.standard_normal(sims)
            u = ndtr(z)
        else:
            u = rng.random(sims)
        v = x[np.minimum(np.searchsorted(cdf, u), dist.SIZE - 1)].astype(float)
        out[key] = v
    return out


def fixture_info(boot, fixtures, gws) -> dict:
    """(pid, gw) -> (position, team, opponent) for the first fixture of the week."""
    first: dict = {}
    for f in fixtures:
        g = f.get("event")
        if g in gws:
            first.setdefault((g, f["team_h"]), f["team_a"])
            first.setdefault((g, f["team_a"]), f["team_h"])
    return {(e["id"], g): (e["element_type"], e["team"], first[(g, e["team"])])
            for e in boot["elements"] for g in gws if (g, e["team"]) in first}


def simulate(boot, field: "rank.Field", scores: dict, draws: dict, options: list[dict], gws: list[int], scale: float,
             base_picks, bench_gw: int | None = None, freehit_gw: int | None = None) -> list[dict]:
    """options: [{id, picks (ids), hit, chip, chip_gw, fh_gw}]. Returns rank-outcome summaries, paired with the option id 'roll'."""
    players = {e["id"]: e for e in boot["elements"]}
    o = rank.own(boot)
    S = len(next(iter(draws.values())))
    zero = np.zeros(S)

    def pts(picks, g, chip):
        lu = valuation.lineup(players, scores, sorted(picks), g, chip)
        tot = zero.copy()
        for pid, w in lu["weights"].items():
            if w:
                tot += w * draws.get((pid, g), zero)
        return tot

    field_pts = zero.copy()
    for g in gws:
        for pid, own_ in o.items():
            if own_ > 0 and (pid, g) in draws:
                field_pts += scale * own_ * draws[(pid, g)]
    exp_edge = sum(valuation.squad_xp(players, scores, base_picks, g, "bboost" if g == bench_gw else None)
                   for g in gws) - float(field_pts.mean())
    shrink = -(1 - rank.EDGE_SHRINK) * exp_edge                                 # one constant for every option
    res = {}
    for op in options:
        mine = zero.copy() - op.get("hit", 0)
        for g in gws:
            picks = op.get("by_gw", {}).get(g, op["picks"])      # transfer options keep using later free transfers
            chip = op.get("chip") if op.get("chip_gw", g) == g else None
            chip = chip or ("bboost" if g == bench_gw else None)
            if g == freehit_gw and not op.get("playing_fh"):     # a later Free Hit: that week is the same whatever you buy now
                picks, chip = base_picks, None
            mine += pts(picks, g, chip)
        z = (field.total + mine + shrink - (field.mean + field_pts)) / field.sd
        res[op["id"]] = N_RANK(field, z)
    ref = res.get("roll")
    out = []
    for op in options:
        r = res[op["id"]]
        row = {"id": op["id"], "rank_p10": int(np.percentile(r, 10)), "rank_p50": int(np.percentile(r, 50)),
               "rank_p90": int(np.percentile(r, 90)), "rank_mean": int(r.mean())}
        if ref is not None:
            gain = ref - r                                                   # places gained vs rolling, per simulated future
            row.update({"gain_mean": int(gain.mean()), "gain_p10": int(np.percentile(gain, 10)), "gain_p50": int(np.percentile(gain, 50)),
                        "gain_p90": int(np.percentile(gain, 90)), "p_beat_roll": round(float((gain > 0.5).mean()), 3)})
        out.append(row)
    return out


def N_RANK(field, z):
    return field.N * (1 - norm.cdf(z))


def run(boot, fixtures, summaries, scores, field, strategies: list[dict], picks0: dict, gws: list[int], as_of: int,
        scale: float, stamp=None, sims: int = SIMS, bench_gw: int | None = None,
        freehit_gw: int | None = None) -> list[dict]:
    def by_gw(ids, s) -> dict:
        res, cur = {}, set(ids)
        for g in gws:
            for m in s.get("later", []):
                if m["gw"] == g:
                    cur = (cur - {m["out"]}) | {m["in"]}
            res[g] = list(cur)
        return res

    roll = next((s for s in strategies if s["id"] == "roll"), {})
    options = [{"id": "roll", "picks": list(picks0), "hit": 0, "by_gw": by_gw(picks0, roll)}]
    for s in strategies:
        if s["id"] == "roll":
            continue
        ids = (set(picks0) - {m["out"] for m in s["moves"]}) | {m["in"] for m in s["moves"]}
        op = {"id": s["id"], "picks": list(ids), "hit": s["hit"], "by_gw": by_gw(ids, s)}
        if s.get("chip") in ("bboost", "3xc"):
            op.update(chip=s["chip"], chip_gw=gws[0])
        if s.get("chip") == "freehit":     # one week with the new squad, otherwise your own (still using free transfers)
            op["by_gw"] = {**by_gw(picks0, s), gws[0]: list(ids)}
            op["playing_fh"] = True
        options.append(op)
    pids = set(picks0) | {p for op in options for w in [op["picks"], *op["by_gw"].values()] for p in w} | {p for p, v in rank.own(boot).items() if v >= 0.004}
    pmfs = player_pmfs(boot, fixtures, summaries, as_of, pids, gws, stamp)
    return simulate(boot, field, scores, draw(pmfs, sims, info=fixture_info(boot, fixtures, set(gws))), options, gws, scale, list(picks0), bench_gw, freehit_gw)

"""Monte Carlo rank: simulate the gameweeks ahead many times and read off what could happen to your rank.

One set of simulated player results is drawn once (from dist.py, so hauls and blanks have realistic odds) and every option is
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
    for pid in pids:
        for g in gws:
            key = (pid, g)
            if key not in cache:
                if ctx is None:
                    ctx = model.Context(boot, fixtures, summaries, as_of, model.Params())
                el = ctx.players[pid]
                fl = fx_by_gw[g].get(el["team"], [])
                if not fl:
                    cache[key] = None
                    continue
                pm = models.get(pid) or models.setdefault(pid, model.PlayerModel(ctx, pid))
                k = max(g - as_of, 0)
                av, _ = model.availability_factors(el, k)
                pos = el["element_type"]
                pmf = dist.combine([dist.fixture_pmf(pm, pm.fixture_components(ctx, pos, el["team"], opp, home, k), pos,
                                                     model.POS_KEY[pos], ctx.sc) for opp, home in fl])
                cache[key] = dist.with_availability(pmf, av)
            if cache[key] is not None:
                out[key] = cache[key]
    if len(_PMF) > 4:
        _PMF.pop(next(iter(_PMF)))
    return out


def draw(pmfs: dict, sims: int, seed: int = 7) -> dict:
    """{(pid, gw): array of simulated points}; one shared set of futures. Spread widened by dist.SD_CAL (backtest)."""
    rng = np.random.default_rng(seed)
    out = {}
    x = np.arange(dist.SIZE) - dist.OFF
    for key, pmf in pmfs.items():
        cdf = np.cumsum(pmf)
        cdf /= cdf[-1]
        v = x[np.minimum(np.searchsorted(cdf, rng.random(sims)), dist.SIZE - 1)].astype(float)
        mu = float((pmf * x).sum() / pmf.sum())
        out[key] = mu + dist.SD_CAL * (v - mu)
    return out


def simulate(boot, field: "rank.Field", scores: dict, draws: dict, options: list[dict], gws: list[int], scale: float,
             base_picks) -> list[dict]:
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
    exp_edge = sum(valuation.squad_xp(players, scores, base_picks, g) for g in gws) - float(field_pts.mean())
    shrink = -(1 - rank.EDGE_SHRINK) * exp_edge                                 # one constant for every option
    res = {}
    for op in options:
        mine = zero.copy() - op.get("hit", 0)
        for g in gws:
            picks = op["picks"]
            chip = op.get("chip") if op.get("chip_gw", g) == g else None
            if op.get("fh_gw") is not None and g != op["fh_gw"]:
                picks = base_picks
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
        scale: float, stamp=None, sims: int = SIMS) -> list[dict]:
    options = [{"id": "roll", "picks": list(picks0), "hit": 0}]
    for s in strategies:
        if s["id"] == "roll":
            continue
        ids = (set(picks0) - {m["out"] for m in s["moves"]}) | {m["in"] for m in s["moves"]}
        op = {"id": s["id"], "picks": list(ids), "hit": s["hit"]}
        if s.get("chip") in ("bboost", "3xc"):
            op.update(chip=s["chip"], chip_gw=gws[0])
        if s.get("chip") == "freehit":
            op.update(fh_gw=gws[0], picks=list(ids))
        options.append(op)
    pids = set(picks0) | {p for op in options for p in op["picks"]} | {p for p, v in rank.own(boot).items() if v >= 0.004}
    pmfs = player_pmfs(boot, fixtures, summaries, as_of, pids, gws, stamp)
    return simulate(boot, field, scores, draw(pmfs, sims), options, gws, scale, list(picks0))

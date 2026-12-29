"""Exact squad optimiser (mixed-integer program) used for Wildcard / Free Hit planning.

Picks a legal 15-man squad and, for every gameweek in `gws`, the best XI + captain from it, maximising
projected points. Bench players count at BENCH_WEIGHT (ONE_WEEK_BENCH / ONE_WEEK_BENCH_GK for a single week) so the bench is not left empty-handed.
Budget: players already in your squad cost their sell price, new players their current price, and the
total may not exceed bank + sell value of your current squad.
"""
from __future__ import annotations

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix

from . import rules

BENCH_WEIGHT = 0.1
# A one-week squad (Free Hit): a bench player only scores when a starter does not play, so his weight is that chance.
# Likely starters miss about 10% of weeks (outfield) and 4% (keepers), scripts/quickwin_evidence.py. With 10 outfield
# starters the 1st/2nd/3rd substitute is needed with P = .65/.26/.07: average .33, taken as 0.2 because the squad is
# picked after team news (fewer surprise absences). The reserve keeper only ever covers one man.
ONE_WEEK_BENCH = 0.2
ONE_WEEK_BENCH_GK = 0.04
POOL_PER_POS = {1: 10, 2: 30, 3: 30, 4: 20}
XI_LIMITS = {1: (1, 1), 2: (3, 5), 3: (2, 5), 4: (1, 3)}


def solve(players: dict[int, dict], scores: dict, gws: list[int], current_sell: dict[int, int], bank: int,
          bench_boost: bool = False, min_play: float = 0.0, time_limit: float = 20.0,
          max_changes: int | None = None, bench_gws: frozenset | set = frozenset(), triple_gws: frozenset | set = frozenset()) -> dict | None:
    """Returns {"squad": [ids], "objective": float} or None if infeasible."""
    budget = bank + sum(current_sell.values())
    def bench_weight(e):
        if len(gws) > 1:
            return BENCH_WEIGHT
        return ONE_WEEK_BENCH_GK if players[e]["element_type"] == 1 else ONE_WEEK_BENCH

    def xp(e, g):
        return scores[e].by_gw.get(g, 0.0)

    def cost(e):
        return current_sell.get(e, players[e]["now_cost"])

    # candidate pool: best by projected points, best value for money, cheapest enablers, current squad
    pool: set[int] = set(current_sell)
    for pos, n in POOL_PER_POS.items():
        ids = [e for e, p in players.items() if p["element_type"] == pos and p.get("status") != "u"
               and scores[e].p_play > min_play]
        tot = {e: sum(xp(e, g) for g in gws) for e in ids}
        pool.update(sorted(ids, key=lambda e: -tot[e])[:n])
        pool.update(sorted(ids, key=lambda e: -tot[e] / max(cost(e), 1))[:n // 2])
        pool.update(sorted([e for e in ids if tot[e] > 0], key=cost)[:4])
    ids = sorted(pool)
    n, G = len(ids), len(gws)
    # variable layout: x[n] | y[n*G] | c[n*G]
    X = lambda i: i
    Y = lambda i, g: n + i * G + g
    C = lambda i, g: n + n * G + i * G + g
    nv = n + 2 * n * G
    obj = np.zeros(nv)
    for i, e in enumerate(ids):
        spare = bench_weight(e)
        for g, gw in enumerate(gws):
            v = xp(e, gw)
            bb = bench_boost or gw in bench_gws          # Bench Boost week: the whole squad scores
            obj[Y(i, g)] -= v * (1 - spare) if not bb else 0.0
            obj[X(i)] -= v * spare if not bb else v
            obj[C(i, g)] -= v * (2 if gw in triple_gws else 1)   # Triple Captain week: the armband is worth 3x, not 2x
    rows, lb, ub = [], [], []

    def add(coefs: dict[int, float], lo: float, hi: float):
        rows.append(coefs); lb.append(lo); ub.append(hi)

    add({X(i): 1 for i in range(n)}, 15, 15)
    for pos, k in rules.SQUAD_SHAPE.items():
        add({X(i): 1 for i, e in enumerate(ids) if players[e]["element_type"] == pos}, k, k)
    teams: dict[int, list[int]] = {}
    for i, e in enumerate(ids):
        teams.setdefault(players[e]["team"], []).append(i)
    for members in teams.values():
        if len(members) > rules.MAX_PER_TEAM:
            add({X(i): 1 for i in members}, 0, rules.MAX_PER_TEAM)
    add({X(i): cost(e) for i, e in enumerate(ids)}, 0, budget)
    if max_changes is not None:   # keep at least 15 - max_changes of the current squad (i.e. <= k transfers)
        add({X(i): 1 for i, e in enumerate(ids) if e in current_sell}, 15 - max_changes, 15)
    for g in range(G):
        for i in range(n):
            add({Y(i, g): 1, X(i): -1}, -1, 0)           # y <= x
            add({C(i, g): 1, Y(i, g): -1}, -1, 0)        # c <= y
        add({Y(i, g): 1 for i in range(n)}, 11, 11)
        add({C(i, g): 1 for i in range(n)}, 1, 1)
        for pos, (lo, hi) in XI_LIMITS.items():
            add({Y(i, g): 1 for i, e in enumerate(ids) if players[e]["element_type"] == pos}, lo, hi)
    A = lil_matrix((len(rows), nv))
    for r, coefs in enumerate(rows):
        for col, v in coefs.items():
            A[r, col] = v
    res = milp(obj, constraints=LinearConstraint(A.tocsr(), lb, ub), integrality=np.ones(nv),
               bounds=(0, 1), options={"time_limit": time_limit, "mip_rel_gap": 1e-3})
    if res.x is None:
        return None
    x = res.x
    return {"squad": [ids[i] for i in range(n) if x[X(i)] > 0.5], "objective": -float(res.fun)}


LATER_POOL = {1: 5, 2: 14, 3: 14, 4: 9}


def free_transfers_path(players: dict[int, dict], scores: dict, picks: dict[int, int], bank: int, gws: list[int], ft: int,
                        ft_value: float, time_limit: float = 5.0, bench_gws: frozenset | set = frozenset(),
                        fixed: dict[int, list[tuple[int, int]]] | None = None) -> tuple[dict, list[dict], int]:
    """The best use of the free transfers over the weeks `gws`, planned as one problem: which swaps to make in which week
    (or bank), maximising projected points of each week's best XI + captain, plus ft_value per free transfer left at the end.
    picks: {id: sell price}; ft: free transfers held entering gws[0]; each week earns one more, up to the cap. No hits.
    In a week listed in bench_gws (Bench Boost) all fifteen score.
    Prices are held at today's. A player sold here is not bought back (his sell price is below his buy price).
    fixed: {gw: [(out, in)]} transfers you have already planned. They are made in that week whatever else is chosen (costing a
    hit if no free transfer is left), except where an earlier move has already sold the player or bought the replacement.
    Returns ({gw: squad ids}, moves, free transfers held after the window)."""
    cap, W = rules.MAX_BANKED_FREE_TRANSFERS, len(gws)
    if not W:
        return {}, [], ft
    total = {e: sum(scores[e].by_gw.get(g, 0.0) for g in gws) for e in players}
    pool: set[int] = set(picks)
    for pos, n in LATER_POOL.items():
        ids = [e for e, p in players.items() if e not in picks and p["element_type"] == pos and p.get("status") != "u"
               and scores[e].p_play >= 0.5]
        pool.update(sorted(ids, key=lambda e: -total[e])[:n])
        pool.update(sorted(ids, key=lambda e: -total[e] / max(players[e]["now_cost"], 1))[:n // 2])
        pool.update(sorted([e for e in ids if total[e] > 0], key=lambda e: players[e]["now_cost"])[:2])
    forced, have = {}, set(picks)                    # the planned moves that still make sense from this squad
    for g in gws:
        for out_, in_ in (fixed or {}).get(g, []):
            if out_ in have and in_ not in have and in_ in players:
                have = (have - {out_}) | {in_}
                forced.setdefault(g, []).append((out_, in_))
                pool.add(in_)
    ids = sorted(pool)
    n = len(ids)
    at = {e: i for i, e in enumerate(ids)}
    # per player and week: x in squad, y in XI, c captain, b bought, s sold; then t transfers and f free transfers held
    X, Y, C, B, S = (lambda i, k, v=v: v * n * W + i * W + k for v in range(5))
    F = lambda k: 5 * n * W + k                      # k = 0..W
    H = lambda k: 5 * n * W + W + 1 + k              # planned moves that have to be paid for
    Z = lambda k: 5 * n * W + 2 * W + 1 + k          # 1 if the free transfers cover every planned move that week
    nv = 5 * n * W + 3 * W + 1
    obj, lo, hi, integer = np.zeros(nv), np.zeros(nv), np.ones(nv), np.zeros(nv)
    integer[[Z(k) for k in range(W)]] = 1
    for i, e in enumerate(ids):
        for k, g in enumerate(gws):
            integer[X(i, k)] = 1                     # y, c, b, s come out whole once the squads are
            v = scores[e].by_gw.get(g, 0.0)
            obj[X(i, k)] = -v if g in bench_gws else 0.0
            obj[Y(i, k)] = 0.0 if g in bench_gws else -v
            obj[C(i, k)] = -v
    for k in range(W + 1):
        hi[F(k)] = cap
    lo[F(0)] = hi[F(0)] = min(ft, cap)
    obj[F(W)] = -ft_value
    for k, g in enumerate(gws):
        hi[H(k)] = len(forced.get(g, []))
        obj[H(k)] = rules.HIT_COST
        for out_, in_ in forced.get(g, []):
            lo[S(at[out_], k)] = 1
            lo[B(at[in_], k)] = 1
    rows, lb, ub = [], [], []

    def add(coefs, a, b):
        rows.append(coefs); lb.append(a); ub.append(b)

    clubs: dict[int, list[int]] = {}
    for i, e in enumerate(ids):
        clubs.setdefault(players[e]["team"], []).append(i)
    money: dict[int, float] = {}                     # running net spend
    for k, g in enumerate(gws):
        f = len(forced.get(g, []))
        if f:        # a hit may only pay for a planned move the free transfers cannot cover, never for an extra one
            add({F(k): 1, Z(k): -f}, 0, np.inf)                       # covered: free transfers >= planned moves
            add({H(k): 1, Z(k): f}, -np.inf, f)                       # covered: nothing to pay
            add({F(k): 1, Z(k): -rules.MAX_BANKED_FREE_TRANSFERS}, -np.inf, f - 1)   # not covered: fewer free than planned
        add({X(i, k): 1 for i in range(n)}, 15, 15)
        add({Y(i, k): 1 for i in range(n)}, 11, 11)
        add({C(i, k): 1 for i in range(n)}, 1, 1)
        for pos, num in rules.SQUAD_SHAPE.items():
            members = [i for i, e in enumerate(ids) if players[e]["element_type"] == pos]
            add({X(i, k): 1 for i in members}, num, num)
            add({Y(i, k): 1 for i in members}, *XI_LIMITS[pos])
        for members in clubs.values():
            have = sum(1 for i in members if ids[i] in picks)
            add({X(i, k): 1 for i in members}, 0, max(rules.MAX_PER_TEAM, have))
        for i, e in enumerate(ids):
            add({Y(i, k): 1, X(i, k): -1}, -1, 0)
            add({C(i, k): 1, Y(i, k): -1}, -1, 0)
            held = 1 if e in picks else 0
            change = {X(i, k): 1, B(i, k): -1, S(i, k): 1}
            if k:
                change[X(i, k - 1)] = -1
            add(change, 0 if k else held, 0 if k else held)          # x now = x before + bought - sold
            add({B(i, k): 1, S(i, k): 1}, 0, 1)
            if held:
                hi[B(i, k)] = 0
            now = players[e]["now_cost"]
            money[B(i, k)] = now
            money[S(i, k)] = -picks.get(e, now)
        add(dict(money), -np.inf, bank)
        bought = {B(i, k): 1 for i in range(n)}
        add({**bought, F(k): -1, H(k): -1}, -np.inf, 0)              # only free transfers, plus planned ones paid for
        add({**bought, F(k + 1): 1, F(k): -1, H(k): -1}, -np.inf, 1)  # left over, plus one
    A = lil_matrix((len(rows), nv))
    for r, coefs in enumerate(rows):
        for col, v in coefs.items():
            A[r, col] = v
    res = milp(obj, constraints=LinearConstraint(A.tocsr(), lb, ub), integrality=integer,
               bounds=Bounds(lo, hi), options={"time_limit": time_limit, "mip_rel_gap": 1e-4})
    if res.x is None and forced:          # a planned move no longer fits (money or club limit): plan the weeks without it
        return free_transfers_path(players, scores, picks, bank, gws, ft, ft_value, time_limit, bench_gws)
    squads, moves, held_ft, cur = {}, [], min(ft, cap), set(picks)
    for k, g in enumerate(gws):
        new = cur if res.x is None else {ids[i] for i in range(n) if res.x[X(i, k)] > 0.5}
        order = lambda e: (players[e]["element_type"], -players[e]["now_cost"], e)
        mine = [(o, i) for o, i in forced.get(g, []) if o in cur - new and i in new - cur]
        outs = sorted(cur - new - {o for o, _ in mine}, key=order)
        ins = sorted(new - cur - {i for _, i in mine}, key=order)
        for o, i in mine + list(zip(outs, ins)):
            moves.append({"gw": g, "out": o, "in": i, "out_name": players[o]["web_name"], "in_name": players[i]["web_name"],
                          **({"planned": True} if (o, i) in mine else {})})
        held_ft = min(max(held_ft - len(new - cur), 0) + 1, cap)
        squads[g], cur = set(new), new
    return squads, moves, held_ft

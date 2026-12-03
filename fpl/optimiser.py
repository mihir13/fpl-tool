"""Exact squad optimiser (mixed-integer program) used for Wildcard / Free Hit planning.

Picks a legal 15-man squad and, for every gameweek in `gws`, the best XI + captain from it, maximising
projected points. Bench players count at BENCH_WEIGHT so the bench is not left empty-handed.
Budget: players already in your squad cost their sell price, new players their current price, and the
total may not exceed bank + sell value of your current squad.
"""
from __future__ import annotations

import numpy as np
from scipy.optimize import LinearConstraint, milp
from scipy.sparse import lil_matrix

from . import rules

BENCH_WEIGHT = 0.1
POOL_PER_POS = {1: 10, 2: 30, 3: 30, 4: 20}
XI_LIMITS = {1: (1, 1), 2: (3, 5), 3: (2, 5), 4: (1, 3)}


def solve(players: dict[int, dict], scores: dict, gws: list[int], current_sell: dict[int, int], bank: int,
          bench_boost: bool = False, min_play: float = 0.0, time_limit: float = 20.0,
          max_changes: int | None = None, bench_gws: frozenset | set = frozenset(), triple_gws: frozenset | set = frozenset()) -> dict | None:
    """Returns {"squad": [ids], "objective": float} or None if infeasible."""
    budget = bank + sum(current_sell.values())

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
        for g, gw in enumerate(gws):
            v = xp(e, gw)
            bb = bench_boost or gw in bench_gws          # Bench Boost week: the whole squad scores
            obj[Y(i, g)] -= v * (1 - BENCH_WEIGHT) if not bb else 0.0
            obj[X(i)] -= v * BENCH_WEIGHT if not bb else v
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

"""Points distribution for one player in one fixture, built from the same inputs as model.fixture_components.

The projection model gives the *mean*; this gives the *shape*: P(blank), P(haul), spread. Each factor is drawn from its own
distribution (goals, assists Poisson; goals conceded Poisson so clean sheet and conceded points are tied together; saves
Poisson; defensive contribution and cards Bernoulli; bonus conditional on goal involvement) and convolved.
Players are in one of three minute states: 60+ minutes, a sub appearance, or not used. Calibrated against the backtest
(see docs/MODEL.md): mean, variance and P(>=9) by projected-points band.
"""
from __future__ import annotations

import math

import numpy as np

OFF, SIZE = 12, 72            # pmf index i means points i - OFF
HAUL = 9
# The rates behind the mean are themselves uncertain (a striker's true xG/90 is not known). Mixing over rate multipliers (mean 1)
# makes goals/assists over-dispersed, which is what the backtest shows (a plain Poisson under-states hauls by ~40%).
MULTS = (0.154, 0.695, 1.93, 3.86)    # weighted mean = 1.0
WTS = (0.30, 0.40, 0.25, 0.05)
# Even so the tail is thin: backtest hauls (>=9) run ~1.6x the model, sd ~1.07x (penalties, bonus, correlated events). Calibrated here.
HAUL_CAL, SD_CAL = 1.6, 1.07
_BONUS = np.array([[.86, .07, .04, .03], [.45, .22, .18, .15], [.12, .20, .28, .40]])   # P(bonus=0..3 | goal involvements 0,1,2+)


def _pois(lam: float, n: int = 9) -> np.ndarray:
    lam = max(lam, 1e-9)
    p = np.empty(n)
    p[0] = math.exp(-lam)
    for k in range(1, n):
        p[k] = p[k - 1] * lam / k
    p[-1] += max(0.0, 1 - p.sum())
    return p


def _delta(pts: int = 0) -> np.ndarray:
    a = np.zeros(SIZE)
    a[OFF + pts] = 1.0
    return a


def _conv(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return np.convolve(a, b)[OFF:OFF + SIZE]


def _from_points(pts: dict[int, float]) -> np.ndarray:
    a = np.zeros(SIZE)
    for k, v in pts.items():
        if 0 <= OFF + k < SIZE:
            a[OFF + k] += v
    return a


def _bonus_table(kappa: float) -> np.ndarray:
    t = _BONUS * (kappa ** np.arange(4))
    return t / t.sum(axis=1, keepdims=True)


def _state(sc, key, pos, lam_g, lam_a, bonus_target, conceded, saves_mean, dc, yel, app_pts, with_defence) -> np.ndarray:
    """Distribution of points in one minute state."""
    g_pts, a_pts = sc["goals_scored"][key], sc["assists"]
    pg, pa = _pois(lam_g), _pois(lam_a)
    joint = np.outer(pg, pa)                                       # P(goals=i, assists=j)
    n_inv = np.minimum(np.add.outer(np.arange(len(pg)), np.arange(len(pa))), 2)
    p_n = np.array([joint[n_inv == k].sum() for k in range(3)])
    if bonus_target is None:
        tab = np.tile(np.array([1.0, 0, 0, 0]), (3, 1))
    else:                                                          # tilt so expected bonus matches the model's mean
        lo, hi = 0.3, 6.0
        for _ in range(24):
            mid = (lo * hi) ** 0.5
            m = float((p_n[:, None] * _bonus_table(mid) * np.arange(4)).sum())
            lo, hi = (mid, hi) if m < bonus_target else (lo, mid)
        tab = _bonus_table((lo * hi) ** 0.5)
    arr = np.zeros(SIZE)
    for i in range(len(pg)):
        for j in range(len(pa)):
            pr = joint[i, j]
            if pr < 1e-7:
                continue
            base = g_pts * i + a_pts * j + app_pts
            tb = tab[min(i + j, 2)]
            for b in range(4):
                if tb[b] > 1e-9 and 0 <= OFF + base + b < SIZE:
                    arr[OFF + base + b] += pr * tb[b]
    if with_defence:
        cs_p = sc["clean_sheets"][key]
        gc_p = sc["goals_conceded"][key]
        pc = _pois(conceded, 12)
        defn = {}
        for c in range(len(pc)):
            pts = (cs_p if c == 0 else 0) + gc_p * (c // 2)
            defn[pts] = defn.get(pts, 0.0) + pc[c]
        arr = _conv(arr, _from_points(defn))
        if saves_mean > 0:
            ps = _pois(saves_mean, 14)
            sv = {}
            for s in range(len(ps)):
                sv[sc["saves"] * (s // 3)] = sv.get(sc["saves"] * (s // 3), 0.0) + ps[s]
            arr = _conv(arr, _from_points(sv))
        if dc > 0:
            arr = _conv(arr, _from_points({0: 1 - dc, sc["defensive_contribution"][key]: dc}))
    cards = {0: 1 - yel - 0.012, sc["yellow_cards"]: yel, sc["red_cards"]: 0.012}
    return _conv(arr, _from_points(cards))


def fixture_pmf(pm, c: dict, pos: int, key: str, sc: dict) -> np.ndarray:
    """c = PlayerModel.fixture_components(...) (with _inputs). Returns the pmf over points (index i = i - OFF)."""
    inp = c["_inputs"]
    pf, ps = pm.p60, pm.p_sub
    p0 = max(0.0, 1 - pf - ps)
    mf = min(max(pm.m60avg, 45.0) / 90, 1.1)
    ratio = inp["ratio_att"]
    bonus_full = None
    if pf > 0.02:
        bonus_full = min(2.6, max(c["bonus"] / pf, 0.0))
    yel_f = min(0.5, pm.yel90 * mf)
    full = sum(w * _state(sc, key, pos, pm.g90 * mf * ratio * m, pm.a90 * mf * ratio * m, bonus_full, inp["opp_xg"],
                          (pm.saves90 * mf * inp["opp_shots"]) if pos == 1 else 0.0, pm.dc, yel_f, sc["long_play"], True)
               for m, w in zip(MULTS, WTS))
    sub = sum(w * _state(sc, key, pos, pm.g90 * (20 / 90) * ratio * m, pm.a90 * (20 / 90) * ratio * m, None, 0.0, 0.0, 0.0,
                         min(0.5, pm.yel90 * 20 / 90), sc["short_play"], False)
              for m, w in zip(MULTS, WTS)) if ps > 0.005 else _delta(0)
    return pf * full + ps * sub + p0 * _delta(0)


def calibrate(pmf: np.ndarray) -> np.ndarray:
    """Reshape a pmf so P(9+) matches the backtest-calibrated haul chance while the mean stays exactly where it was.
    Three regions (<=2, 3-8, 9+) keep their own shapes; their weights are set so the tail mass hits the target and the mean is
    unchanged (the extra haul mass is paid for by mid-range outcomes turning into low ones). Returns the input if that is impossible."""
    x = (np.arange(SIZE) - OFF).astype(float)
    pmf = pmf / pmf.sum()
    mean = float((pmf * x).sum())
    lo, hi = OFF + 3, OFF + HAUL
    parts = [pmf[:lo], pmf[lo:hi], pmf[hi:]]
    mass = [p.sum() for p in parts]
    if mass[2] < 1e-5 or mass[0] < 1e-6 or mass[1] < 1e-6 or mean < 0.2:
        return pmf
    cal = HAUL_CAL - (HAUL_CAL - 1.0) * min(max((mean - 3.5) / 1.5, 0.0), 1.0)
    a = min(0.6, mass[2] * cal)
    xs = [x[:lo], x[lo:hi], x[hi:]]
    mu = [float((p * xx).sum() / m) for p, xx, m in zip(parts, xs, mass)]
    if abs(mu[1] - mu[0]) < 1e-9:
        return pmf
    b = (mean - a * mu[2] - (1 - a) * mu[0]) / (mu[1] - mu[0])      # weight of the middle region
    c = 1 - a - b
    if b < 0 or c < 0:
        return pmf
    out = np.zeros(SIZE)
    for w, p, m, sl in ((c, parts[0], mass[0], slice(0, lo)), (b, parts[1], mass[1], slice(lo, hi)), (a, parts[2], mass[2], slice(hi, SIZE))):
        out[sl] = w * p / m
    return out


def combine(pmfs: list[np.ndarray]) -> np.ndarray:
    out = pmfs[0]
    for q in pmfs[1:]:
        out = _conv(out, q)
    return out


def with_availability(pmf: np.ndarray, av: float) -> np.ndarray:
    return av * pmf + (1 - av) * _delta(0)


def summary(pmf: np.ndarray) -> dict:
    x = np.arange(SIZE) - OFF
    mean = float((pmf * x).sum())
    var = float((pmf * (x - mean) ** 2).sum())
    raw = float(pmf[OFF + HAUL:].sum())
    cal = HAUL_CAL - (HAUL_CAL - 1.0) * min(max((mean - 3.5) / 1.5, 0.0), 1.0)   # fades to 1.0 by 5 pts: the top end is sparse and was over-called
    return {"mean": mean, "sd": math.sqrt(max(var, 0)) * SD_CAL, "haul": min(0.6, raw * cal), "haul_raw": raw,
            "blank": float(pmf[:OFF + 3].sum())}

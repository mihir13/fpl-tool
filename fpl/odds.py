"""Betting-market view of each match: bookmaker odds -> expected goals for both sides.

Input rows are football-data.co.uk CSV rows. Only the pre-match average prices are used (AvgH/D/A, Avg>2.5/<2.5), never the
closing prices, which include news that arrives after the FPL deadline.
"""
from __future__ import annotations

import csv
import io
import math

import numpy as np
from scipy.optimize import least_squares

# football-data.co.uk name -> FPL short name
TEAMS = {"Arsenal": "ARS", "Aston Villa": "AVL", "Bournemouth": "BOU", "Brentford": "BRE", "Brighton": "BHA", "Chelsea": "CHE",
         "Coventry": "COV", "Crystal Palace": "CRY", "Everton": "EVE", "Fulham": "FUL", "Hull": "HUL", "Ipswich": "IPS",
         "Leeds": "LEE", "Liverpool": "LIV", "Man City": "MCI", "Man United": "MUN", "Newcastle": "NEW",
         "Nott'm Forest": "NFO", "Sunderland": "SUN", "Tottenham": "TOT", "West Ham": "WHU", "Wolves": "WOL", "Burnley": "BUR"}
_N = 11


def _probs(lh: float, la: float) -> tuple[float, float, float, float]:
    """P(home win), P(draw), P(away win), P(3+ goals) for independent Poisson scores."""
    k = np.arange(_N)
    fact = np.array([math.factorial(i) for i in k], float)
    m = np.outer(np.exp(-lh) * lh ** k / fact, np.exp(-la) * la ** k / fact)
    m /= m.sum()
    total = k[:, None] + k[None, :]
    return np.tril(m, -1).sum(), np.trace(m), np.triu(m, 1).sum(), m[total >= 3].sum()


def expected_goals(home: float, draw: float, away: float, over: float, under: float) -> tuple[float, float]:
    """Decimal odds -> (home expected goals, away expected goals). The bookmaker margin is removed proportionally."""
    r = np.array([1 / home, 1 / draw, 1 / away])
    r /= r.sum()
    po = (1 / over) / (1 / over + 1 / under)
    target = np.array([*r, po])
    fit = least_squares(lambda x: np.array(_probs(*x)) - target, x0=[1.5, 1.2], bounds=([0.1, 0.1], [5.0, 5.0]))
    return float(fit.x[0]), float(fit.x[1])


def parse(text: str, boot: dict) -> dict[tuple[int, int], tuple[float, float]]:
    """CSV text -> {(home team id, away team id): (home xG, away xG)} for Premier League rows with complete prices."""
    ids = {t["short_name"]: t["id"] for t in boot["teams"]}
    out = {}
    for row in csv.DictReader(io.StringIO(text.lstrip("﻿"))):
        if row.get("Div") != "E0":
            continue
        h, a = ids.get(TEAMS.get(row.get("HomeTeam", ""))), ids.get(TEAMS.get(row.get("AwayTeam", "")))
        try:
            prices = [float(row[c]) for c in ("AvgH", "AvgD", "AvgA", "Avg>2.5", "Avg<2.5")]
        except (KeyError, TypeError, ValueError):
            continue
        if h and a and min(prices) > 1:
            out[h, a] = expected_goals(*prices)
    return out

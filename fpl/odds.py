"""Betting-market view of each match: bookmaker odds -> expected goals for both sides.

Input rows are football-data.co.uk CSV rows: the season's results file (matches already played) and fixtures.csv (the coming
matches, which live projections need). Both are cached under data/odds by the daily ingest. Only the pre-match average prices
are used (AvgH/D/A, Avg>2.5/<2.5), never the closing prices, which include news that arrives after the FPL deadline.
"""
from __future__ import annotations

import csv
import io
import logging
import math
from pathlib import Path

import numpy as np
import requests
from scipy.optimize import least_squares

from . import config, model

log = logging.getLogger(__name__)
BASE = "https://www.football-data.co.uk/"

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


# -- fetch / cache --------------------------------------------------------
def season(boot: dict) -> str:
    """football-data's season code from the first deadline: 2026/27 -> "2627"."""
    y = int(min(e["deadline_time"] for e in boot["events"] if e.get("deadline_time"))[:4])
    return f"{y % 100:02d}{(y + 1) % 100:02d}"


def _files(boot: dict, folder=None) -> list[tuple[str, Path]]:
    """(url, cache file) pairs; later files win where both price a match."""
    d, s = Path(folder or config.DATA_DIR / "odds"), season(boot)
    return [(BASE + "fixtures.csv", d / f"fixtures_{s}.csv"), (BASE + f"mmz4281/{s}/E0.csv", d / f"E0_{s}.csv")]


def _download(url: str) -> str:
    r = requests.get(url, timeout=30, headers={"User-Agent": config.USER_AGENT})
    r.raise_for_status()
    return r.content.decode("utf-8-sig", errors="replace")


def refresh(boot: dict, get=None, folder=None) -> dict:
    """Download both files. A failed or unusable download keeps the previous copy. Never raises.
    Returns {file name: matches priced, or "failed: ..."}."""
    try:
        files = _files(boot, folder)
    except Exception as e:
        return {"failed": str(e)}
    out = {}
    for url, path in files:
        try:
            text = (get or _download)(url)
            n = len(parse(text, boot))
            if n:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".tmp")
                tmp.write_text(text, encoding="utf-8")
                tmp.replace(path)
            out[path.name] = n
        except Exception as e:       # offline, their site changed, odd CSV: projections work without odds
            log.warning("odds download failed for %s: %s", url, e)
            out[path.name] = f"failed: {e}"
    return out


_PARSED: dict = {}


def load(boot: dict, folder=None) -> dict[tuple[int, int], tuple[float, float]]:
    """Expected goals for every match priced in the cached files; {} if there are none. Never raises."""
    out: dict = {}
    try:
        for _, path in _files(boot, folder):
            if not path.exists():
                continue
            key = (str(path), path.stat().st_mtime_ns, tuple((t["id"], t["short_name"]) for t in boot["teams"]))
            if key not in _PARSED:
                if len(_PARSED) >= 4:
                    _PARSED.clear()
                _PARSED[key] = parse(path.read_text(encoding="utf-8"), boot)
            out.update(_PARSED[key])
    except Exception as e:
        log.warning("cached odds unreadable: %s", e)
    return out


def params(boot: dict) -> model.Params:
    """Model settings for live projections: the default model, plus the betting market if FPL_MARKET_WEIGHT is above 0."""
    w = config.MARKET_WEIGHT
    market = load(boot) if w > 0 else None
    return model.Params(market=market, market_weight=w) if market else model.Params()

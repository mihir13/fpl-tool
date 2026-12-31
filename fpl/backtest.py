"""Leak-free backtest: predict gameweek g using only rounds before g, compare with actual points.

Evaluated on 'relevant' players (minutes in at least one of the 3 GWs before g) who had a fixture in g,
so injured / benched regulars count as the misses they are. Baselines use the same information.

FPL's team ratings and injury flags change during the season, and today's ratings already reflect later results. So each week is
replayed with the ones saved before its deadline (`known`), or with neither where nothing was saved (before GW14).
"""
from __future__ import annotations

import numpy as np
from scipy.stats import spearmanr

from . import db, model


FLAGS = ("status", "chance_of_playing_next_round", "news", "minutes", "team")


def blind(boot: dict) -> dict:
    """The game data without what only today knows: no injury flags, no FPL team ratings."""
    return dict(boot, elements=[{**e, "status": "a", "chance_of_playing_next_round": None, "news": ""} for e in boot["elements"]],
                teams=[{k: v for k, v in t.items() if not k.startswith("strength")} for t in boot["teams"]])


def known(conn, boot: dict, gws) -> dict[int, dict]:
    """{gw: the game data with the flags, clubs and team ratings saved before that gameweek's deadline}, for gameweeks we have."""
    out = {}
    for e in boot["events"]:
        old = db.snapshot_before(conn, "bootstrap", e["deadline_time"]) if e["id"] in gws else None
        if old:
            then = {x["id"]: x for x in old["elements"]}
            out[e["id"]] = dict(boot, teams=old["teams"], elements=[
                {**x, **{k: then[x["id"]].get(k) for k in FLAGS}} for x in boot["elements"] if x["id"] in then])
    return out


def _rows(summ):
    return {int(k): v.get("history", []) for k, v in summ.items()}


def v1_asof(boot, fixtures, summ, g, ids):
    """The original (v1) recommender evaluated as it would have been before gameweek g - no hindsight."""
    from . import recommend
    hist = _rows(summ)
    els = {e["id"]: e for e in boot["elements"]}
    fdr = {}
    for f in fixtures:
        if f.get("event") == g:
            fdr.setdefault(f["team_h"], []).append(f["team_h_difficulty"])
            fdr.setdefault(f["team_a"], []).append(f["team_a_difficulty"])
    out = []
    for i in ids:
        rows = [r for r in hist[i] if r["round"] < g]
        mins = sum(r["minutes"] for r in rows)
        pts = [r["total_points"] for r in rows]
        fake = dict(els[i], minutes=mins, expected_goals=sum(float(r["expected_goals"]) for r in rows),
                    expected_assists=sum(float(r["expected_assists"]) for r in rows),
                    expected_goals_conceded=sum(float(r["expected_goals_conceded"]) for r in rows),
                    form=(sum(pts[-5:]) / max(len(pts[-5:]), 1)), points_per_game=(sum(pts) / max(len(pts), 1)))
        pg = recommend.per_game_points(fake)
        sp = recommend.start_probability(fake, rows, max(g - 1, 1), g - 1)
        out.append(sum(pg * (1 + recommend.FDR_STEP * (3 - d)) for d in fdr.get(els[i]["team"], [])) * sp)
    return np.array(out)


def collect(boot, fixtures, summ, g, params, use_baselines=True, then=None):
    """then: known(...); a gameweek missing from it is replayed blind."""
    seen = (then or {}).get(g)
    boot = seen or blind(boot)
    here = {e["id"] for e in boot["elements"]}
    hist = {i: rows for i, rows in _rows(summ).items() if i in here}
    rel = {pid for pid, rows in hist.items()
           if any(r["round"] in (g - 3, g - 2, g - 1) and r["minutes"] > 0 for r in rows)}
    actual = {}
    for pid in rel:
        rs = [r for r in hist[pid] if r["round"] == g]
        if rs:
            actual[pid] = sum(r["total_points"] for r in rs)
    ids = sorted(actual)
    pred = model.predict(boot, fixtures, summ, [g], g, params, use_news=bool(seen), only=set(ids))
    pos = {e["id"]: e["element_type"] for e in boot["elements"]}
    out = {"ids": ids, "actual": np.array([actual[i] for i in ids], float),
           "v2": np.array([pred[i].by_gw[g] for i in ids]), "pos": np.array([pos[i] for i in ids])}
    if use_baselines:
        def mean_pts(i, n=None):
            rs = [r["total_points"] for r in hist[i] if r["round"] < g]
            rs = rs[-n:] if n else rs
            return float(np.mean(rs)) if rs else 0.0
        out["v1"] = v1_asof(boot, fixtures, summ, g, ids)
        out["last5"] = np.array([mean_pts(i, 5) for i in ids])
        out["season"] = np.array([mean_pts(i) for i in ids])
    return out


def metrics(actual, pred, top=25):
    err = pred - actual
    top_idx = np.argsort(-pred)[:top]
    return {"mae": float(np.mean(np.abs(err))), "rmse": float(np.sqrt(np.mean(err ** 2))), "bias": float(err.mean()),
            "r": float(np.corrcoef(actual, pred)[0, 1]), "rho": float(spearmanr(actual, pred)[0]),
            "top": float(actual[top_idx].mean())}


def run(boot, fixtures, summ, params=None, start=5, end=12, baselines=True, then=None):
    params = params or model.Params()
    acc: dict[str, list] = {}
    per_gw = []
    for g in range(start, end + 1):
        d = collect(boot, fixtures, summ, g, params, baselines, then)
        for k in ("v2", "v1", "last5", "season"):
            if k in d:
                acc.setdefault(k, []).append((d["actual"], d[k]))
        per_gw.append((g, len(d["ids"])))
    res = {}
    for k, lst in acc.items():
        ms = [metrics(a, p) for a, p in lst]
        res[k] = {m: float(np.mean([x[m] for x in ms])) for m in ms[0]}
        A = np.concatenate([a for a, _ in lst]); P = np.concatenate([p for _, p in lst])
        res[k]["bias_pooled"] = float((P - A).mean())
    res["n_rows"] = sum(n for _, n in per_gw)
    return res

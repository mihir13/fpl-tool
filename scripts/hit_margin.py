"""python scripts/hit_margin.py   (uses FPL_DATA_DIR ingest data) - how much of a transfer's projected gain actually arrives?

For each past gameweek g the model is run using only earlier data. For each widely owned player it picks the replacement it
rates best at up to 0.5m more, then compares the projected gain over g..g+4 with the points the two really scored. The
share that arrived (r) says how far ahead a -4 hit must be projected before it pays: 4 / r, so a margin of 4 / r - 4.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np
from fpl import backtest, db, model, service

boot, fx, summ, ready = service.load_ingested(db.connect())
hist = {int(k): v.get("history", []) for k, v in summ.items()}
pos = {e["id"]: e["element_type"] for e in boot["elements"]}
weeks = []
for g in range(5, ready + 1):
    gws = list(range(g, min(ready, g + 4) + 1))
    before = {i: [r for r in h if r["round"] < g] for i, h in hist.items()}
    rel = {i for i, h in before.items() if any(r["round"] >= g - 3 and r["minutes"] > 0 for r in h)}
    price = {i: before[i][-1]["value"] for i in rel}
    owned = sorted(rel, key=lambda i: -before[i][-1]["selected"])[:80]
    pred = model.predict(backtest.blind(boot), fx, summ, gws, g, model.Params(), use_news=False, only=rel)
    xp = {i: sum(pred[i].by_gw.get(w, 0.0) for w in gws) for i in rel}
    got = {i: sum(r["total_points"] for r in hist[i] if r["round"] in gws) for i in rel}
    pairs = []
    for o in owned:
        cands = [i for i in rel if i != o and pos[i] == pos[o] and price[i] <= price[o] + 5]
        if cands:
            i = max(cands, key=xp.get)
            if xp[i] - xp[o] >= 2:                       # only moves the app might consider
                pairs.append((xp[i] - xp[o], got[i] - got[o]))
    if pairs:
        p, a = np.array(pairs).T
        weeks.append((g, len(gws), len(pairs), p.sum(), a.sum()))
        print(f"GW{g} ({len(gws)} wk): {len(pairs):3} moves, projected {p.mean():5.1f}, actual {a.mean():5.1f}")

W = np.array([(w[3], w[4]) for w in weeks])
rng = np.random.default_rng(7)
boots = [(lambda s: s[:, 1].sum() / s[:, 0].sum())(W[rng.integers(0, len(W), len(W))]) for _ in range(5000)]
r = W[:, 1].sum() / W[:, 0].sum()
lo, hi = np.percentile(boots, [10, 90])
margin = lambda x: 4 / x - 4 if x > 0 else float("inf")
print(f"share of projected gain that arrived: {r:.2f} (80% range {lo:.2f} to {hi:.2f}, resampling {len(W)} weeks)")
print(f"margin needed per hit: {margin(r):.1f} points (80% range {margin(hi):.1f} to {margin(lo):.1f})")

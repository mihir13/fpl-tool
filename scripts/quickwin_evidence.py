"""Evidence behind the clean-sheet calibration, penalty-taker bump and Free Hit bench weight (docs/MODEL.md).

    python scripts/quickwin_evidence.py      (needs ingest data; leak-free replay from GW5)

Caveat: penalty / set-piece orders are read from the latest bootstrap, so that section has mild hindsight.
"""
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fpl import backtest, db, model, optimiser, service, valuation

boot, fx, summ, ready = service.load_ingested(db.connect())
els = {e["id"]: e for e in boot["elements"]}
GWS = range(5, ready + 1)
history = {int(k): v.get("history", []) for k, v in summ.items()}

print(f"clean sheets, GW5-{ready} (team-match level) and player-points metrics")
for s in (1.0, 0.95, 0.92, 0.91, 0.9, 0.87, 0.85, 0.82):
    pred, act = [], []
    for g in GWS:
        ctx = model.Context(boot, fx, summ, g, model.Params(cs_scale=s))
        for f in fx:
            if f.get("event") != g or not f.get("finished"):
                continue
            for t, o, home, conceded in ((f["team_h"], f["team_a"], True, f["team_a_score"]),
                                         (f["team_a"], f["team_h"], False, f["team_h_score"])):
                lam = ctx.avg * ctx.att.get(o, 1) * ctx.dfn.get(t, 1) * ctx.venue(not home) * s
                pred.append(math.exp(-lam))
                act.append(conceded == 0)
    pred, act = np.array(pred), np.array(act, float)
    m = backtest.run(boot, fx, summ, model.Params(cs_scale=s), 5, ready, False)["v2"]
    print(f"cs_scale {s:4}: pred {pred.mean():.4f} actual {act.mean():.4f} brier {((pred - act) ** 2).mean():.4f} n={len(act)}"
          f" | rmse {m['rmse']:.4f} r {m['r']:.4f} rho {m['rho']:.4f} bias {m['bias']:+.3f} top25 {m['top']:.3f}")

print("\nactual minus predicted points (players who played 60+), by set-piece order")
rows = []
for g in GWS:
    d = backtest.collect(boot, fx, summ, g, model.Params(), False)
    for i, a, p in zip(d["ids"], d["actual"], d["v2"]):
        mins = sum(r["minutes"] for r in history[i] if r["round"] == g)
        if mins >= 60:
            rows.append((i, a - p, p))
for key in ("penalties_order", "corners_and_indirect_freekicks_order", "direct_freekicks_order"):
    print(key)
    for o in (1, 2, None):
        sel = [r for r in rows if els[r[0]].get(key) == o]
        if not sel:
            continue
        res = np.array([r[1] for r in sel])
        print(f"  order {o}: n={len(sel)} players={len({r[0] for r in sel})} residual {res.mean():+.3f}"
              f" se {res.std() / len(res) ** .5:.3f} mean predicted {np.mean([r[2] for r in sel]):.2f}")

print("\npenalty bump sweep (cs_scale held at 1.0): residual and RMSE for first-choice takers, and for everyone")
for bump in (0.0, 0.02, 0.03, 0.05, 0.08, 0.12):
    prm = model.Params(cs_scale=1.0, pen_xg90=bump)
    takers = []
    for g in GWS:
        d = backtest.collect(boot, fx, summ, g, prm, False)
        takers += [a - p for i, a, p in zip(d["ids"], d["actual"], d["v2"]) if els[i].get("penalties_order") == 1]
    t = np.array(takers)
    m = backtest.run(boot, fx, summ, prm, 5, ready, False)["v2"]
    print(f"pen_xg90 {bump}: takers n={len(t)} residual {t.mean():+.3f} rmse {(t ** 2).mean() ** .5:.4f}"
          f" | all rmse {m['rmse']:.4f} r {m['r']:.4f} top25 {m['top']:.3f}")

print("\nbefore/after (old = cs_scale 1.0, pen_xg90 0; new = current defaults): r of predicted vs actual points summed over h weeks")
for label, prm in (("old", model.Params(cs_scale=1.0, pen_xg90=0.0)), ("new", model.Params())):
    out = []
    for h in (1, 3, 5):
        rs, errs = [], []
        for g in range(5, ready - h + 2):
            ids = sorted(i for i, rows in history.items() if any(g - 3 <= r["round"] < g and r["minutes"] > 0 for r in rows)
                         and all(any(r["round"] == w for r in rows) for w in range(g, g + h)))
            pred = model.predict(boot, fx, summ, list(range(g, g + h)), g, prm, use_news=False, only=set(ids))
            a = np.array([sum(r["total_points"] for r in history[i] if g <= r["round"] < g + h) for i in ids], float)
            p = np.array([pred[i].total for i in ids])
            rs.append(np.corrcoef(a, p)[0, 1])
            errs.append(((p - a) ** 2).mean() ** .5)
        out.append(f"h={h}: r {np.mean(rs):.4f} rmse {np.mean(errs):.3f}")
    print(f"  {label}  " + " | ".join(out))

print("\nfirst-choice takers (position, penalties missed this season)")
print([(e["web_name"], e["element_type"], e.get("penalties_missed")) for e in boot["elements"] if e.get("penalties_order") == 1])

print("\nhow often a likely starter (60+ in at least 2 of the previous 3 GWs) does not play at all")
for pos, name in ((1, "GKP"), (2, "DEF"), (3, "MID"), (4, "FWD")):
    n = blank = 0
    for i, rs in history.items():
        if els.get(i, {}).get("element_type") != pos:
            continue
        for g in GWS:
            prev = [r for r in rs if g - 3 <= r["round"] < g]
            now = [r for r in rs if r["round"] == g]
            if now and sum(r["minutes"] >= 60 for r in prev) >= 2:
                n += 1
                blank += sum(r["minutes"] for r in now) == 0
    print(f"  {name}: {blank}/{n} = {blank / n:.3f}")

print("\nFree Hit squad for the next gameweek (fresh 100.0m budget), old vs new bench weight")
nxt = ready + 1
sc = model.predict(boot, fx, summ, [nxt], nxt)
new = optimiser.ONE_WEEK_BENCH, optimiser.ONE_WEEK_BENCH_GK
for label, weights in (("old 0.01", (0.01, 0.01)), ("new", new)):
    optimiser.ONE_WEEK_BENCH, optimiser.ONE_WEEK_BENCH_GK = weights
    ids = optimiser.solve(els, sc, [nxt], {}, 1000)["squad"]
    lu = valuation.lineup(els, sc, ids, nxt)
    print(f"  {label:9} XI+captain {lu['xp']:.2f} | bench " + ", ".join(
        f"{els[p['id']]['web_name']} {p['xp']:.1f} (£{els[p['id']]['now_cost'] / 10}m)" for p in lu["bench"]))
optimiser.ONE_WEEK_BENCH, optimiser.ONE_WEEK_BENCH_GK = new

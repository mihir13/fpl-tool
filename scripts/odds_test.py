"""Does blending betting-market expected goals into the projections beat the model alone?

    python scripts/odds_test.py <folder with E0_2627.csv>      (CSV from football-data.co.uk, needs ingest data)

Team level: Poisson log-likelihood of actual goals. Player level: the same leak-free replay as scripts/backtest.py.
"""
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fpl import backtest, db, model, odds, service

conn = db.connect()
boot, fx, summ, ready = service.load_ingested(conn)
then = backtest.known(conn, boot, range(5, ready + 1))
market = odds.parse((Path(sys.argv[1]) / "E0_2627.csv").read_text(encoding="utf-8-sig"), boot)
GWS = list(range(5, ready + 1))
WEIGHTS = [0.0, 0.25, 0.5, 0.75, 1.0]
played = [f for f in fx if f.get("finished") and f.get("event") in GWS]
print(f"matches priced: {sum((f['team_h'], f['team_a']) in market for f in played)} of {len(played)} in GW5-{ready}")

print("\nteam goals (higher log-likelihood and lower error are better)")
print(f'{"weight":>7}{"loglik/side":>13}{"goal MAE":>10}{"clean-sheet Brier":>19}')
for w in WEIGHTS:
    ll, err, brier = [], [], []
    for g in GWS:
        ctx = model.Context(then.get(g) or backtest.blind(boot), fx, summ, g, model.Params())
        for f in (x for x in played if x["event"] == g and (x["team_h"], x["team_a"]) in market):
            h, a = f["team_h"], f["team_a"]
            lh = ctx.avg * ctx.att.get(h, 1) * ctx.dfn.get(a, 1) * ctx.venue(True)
            la = ctx.avg * ctx.att.get(a, 1) * ctx.dfn.get(h, 1) * ctx.venue(False)
            mh, ma = market[h, a]
            for lam, mk, got, conceded_by_other in ((lh, mh, f["team_h_score"], f["team_a_score"]), (la, ma, f["team_a_score"], f["team_h_score"])):
                x = lam ** (1 - w) * mk ** w
                ll.append(got * math.log(x) - x - math.lgamma(got + 1))
                err.append(abs(got - x))
                brier.append((math.exp(-x) - (got == 0)) ** 2)
    print(f"{w:7.2f}{np.mean(ll):13.4f}{np.mean(err):10.3f}{np.mean(brier):19.4f}")

print("\nplayer points")
print(f'{"weight":>7}{"MAE":>8}{"RMSE":>8}{"bias":>8}{"r":>8}{"rho":>8}{"top25":>8}')
per = {}
for w in WEIGHTS:
    prm = model.Params(market=market, market_weight=w)
    res = backtest.run(boot, fx, summ, prm, start=GWS[0], end=ready, then=then)
    m = res["v2"]
    print(f'{w:7.2f}{m["mae"]:8.4f}{m["rmse"]:8.4f}{m["bias"]:8.3f}{m["r"]:8.4f}{m["rho"]:8.4f}{m["top"]:8.3f}')
    per[w] = {g: backtest.collect(boot, fx, summ, g, prm, use_baselines=False, then=then) for g in GWS}

rng = np.random.default_rng(0)
print("\nsquared-error change against no market, by gameweek (negative = market helps)")
for w in WEIGHTS[1:]:
    d = {g: ((per[w][g]["v2"] - per[w][g]["actual"]) ** 2 - (per[0.0][g]["v2"] - per[0.0][g]["actual"]) ** 2) for g in GWS}
    boots = [np.concatenate([d[g] for g in rng.choice(GWS, len(GWS))]).mean() for _ in range(4000)]
    early, late = (np.concatenate([d[g] for g in GWS if cond(g)]).mean() for cond in (lambda g: g <= 8, lambda g: g > 8))
    print(f"w={w:.2f}  mean {np.concatenate(list(d.values())).mean():+.4f}  80% range {np.percentile(boots, 10):+.4f} to {np.percentile(boots, 90):+.4f}"
          f"  better in {sum(v.mean() < 0 for v in d.values())}/{len(GWS)} weeks  GW5-8 {early:+.4f}  GW9+ {late:+.4f}")

"""How much of a chip's promised "better week later" actually arrives?   python scripts/chip_wait.py

For each past gameweek t we project, using only rounds before t, what each chip would be worth now and in every later played week,
for real squads from the top-10k sample. We then compare the promise with what happened:
  now    : play it in GW t
  later  : wait for the week g > t that looked best at t, and play it there (selection made with what was known at g)
realised/promised for "later" divided by the same for "now" is the discount the planner should apply to a future window
(chipplan.FUTURE_DISCOUNT). Needs ingest data and data/rivals/sample.json. No news flags are used (not available historically).
"""
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fpl import backtest, chipplan, config, db, model, optimiser, service, valuation

boot, fx, summ, ready = service.load_ingested(db.connect())
players = {e["id"]: e for e in boot["elements"]}
sample = json.loads((config.DATA_DIR / "rivals" / "sample.json").read_text())
managers = list(sample["top"].values()) if isinstance(sample["top"], dict) else sample["top"]
FH_EVERY = 4    # the Free Hit needs an optimiser run per squad and week: use every 4th manager

hist = {int(k): v.get("history", []) for k, v in summ.items()}
pts, mins = defaultdict(int), defaultdict(int)
for pid, rows in hist.items():
    for r in rows:
        pts[pid, r["round"]] += r["total_points"]
        mins[pid, r["round"]] += r["minutes"]

weeks = [t for t in range(6, ready) if t in {g + 1 for g in sample["gws"]}]
scores = {t: model.predict(backtest.blind(boot), fx, summ, list(range(t, ready + 1)), t, use_news=False) for t in weeks + [ready]}


def actual(lu, g, bench_counts=False):
    """Points actually scored by a chosen lineup, with simple auto-substitutions (no formation rules)."""
    xi, bench = [p["id"] for p in lu["xi"]], [p["id"] for p in lu["bench"]]
    total, spare = 0, [b for b in bench if mins[b, g] > 0]
    for i in xi:
        use = i
        if mins[i, g] == 0 and not bench_counts:
            sub = next((b for b in spare if (players[b]["element_type"] == 1) == (players[i]["element_type"] == 1)), None)
            if sub:
                spare.remove(sub)
                use = sub
        total += pts[use, g] * (2 if i == lu["captain"] else 1)
    return total


def free_hit(sq, sc, g):
    sol = optimiser.solve(players, sc, [g], sq, 0, time_limit=5.0)
    return sol["squad"] if sol else None


def promise(chip, sq, t, g):
    lu = valuation.lineup(players, scores[t], sq, g)
    if chip == "bboost":
        return sum(p["xp"] for p in lu["bench"])
    if chip == "3xc":
        return max(p["xp"] for p in lu["xi"])
    sol = free_hit(sq, scores[t], g)
    return valuation.squad_xp(players, scores[t], sol, g) - lu["xp"] if sol else 0.0


def realised(chip, sq, g):
    lu = valuation.lineup(players, scores[g], sq, g)       # chosen with what was known before GW g
    if chip == "bboost":
        return sum(pts[p["id"], g] for p in lu["bench"])
    if chip == "3xc":
        return pts[lu["captain"], g]
    sol = free_hit(sq, scores[g], g)
    return actual(valuation.lineup(players, scores[g], sol, g), g) - actual(lu, g) if sol else 0.0


rows, pairs, cache = [], [], {}


def real_cached(chip, key, sq, g):
    if (chip, key, g) not in cache:
        cache[chip, key, g] = realised(chip, sq, g)
    return cache[chip, key, g]


for t in weeks:
    for n, m in enumerate(managers):
        picks = m["sq"].get(str(t - 1))
        if not picks or picks.get("chip") == "freehit":      # a Free Hit squad is not the manager's real squad
            continue
        sq = {p[0]: players[p[0]]["now_cost"] for p in picks["p"] if p[0] in players}
        if len(sq) != 15:
            continue
        for chip in ("bboost", "3xc", "freehit"):
            if chip == "freehit" and n % FH_EVERY:
                continue
            pr = {g: promise(chip, sq, t, g) for g in range(t, ready + 1)}
            best = max(range(t + 1, ready + 1), key=pr.get)
            key = (n, t)
            rr = {g: real_cached(chip, key, sq, g) for g in pr}
            rows.append({"chip": chip, "t": t, "best": best, "lead": best - t, "pn": pr[t], "rn": rr[t], "pl": pr[best], "rl": rr[best]})
            pairs += [{"chip": chip, "t": t, "g": g, "lead": g - t, "p": pr[g], "r": rr[g]} for g in pr]
    print(f"GW{t} done", flush=True)

print(f"\nweeks tested: GW{weeks[0]}-{weeks[-1]}, results up to GW{ready}")
print(f'{"chip":8}{"squads":>7}{"now prom":>10}{"now real":>10}{"later prom":>12}{"later real":>12}{"discount":>10}   by start week')
out = {}
for chip in ("bboost", "3xc", "freehit"):
    rs = [r for r in rows if r["chip"] == chip]
    mean = lambda k, s=rs: sum(r[k] for r in s) / len(s)
    ratio = lambda s: (mean("rl", s) / mean("pl", s)) / (mean("rn", s) / mean("pn", s)) if mean("rn", s) > 0 else float("nan")
    per = {t: ratio([r for r in rs if r["t"] == t]) for t in weeks}
    out[chip] = ratio(rs)
    print(f'{chip:8}{len(rs):7}{mean("pn"):10.1f}{mean("rn"):10.1f}{mean("pl"):12.1f}{mean("rl"):12.1f}{out[chip]:10.2f}   '
          + " ".join(f"{t}:{v:.2f}" for t, v in per.items()))
    print(f'{"":8}realised minus now, per squad: {mean("rl") - mean("rn"):+.1f} pts (promised {mean("pl") - mean("pn"):+.1f}); '
          f'average wait {mean("lead"):.1f} weeks')

print("\nrealised / promised for EVERY future week (not only the best one), by how far ahead it was forecast:")
for chip in ("bboost", "3xc", "freehit"):
    ps = [r for r in pairs if r["chip"] == chip]
    line = []
    for lo, hi in ((0, 0), (1, 1), (2, 3), (4, 9)):
        s_ = [r for r in ps if lo <= r["lead"] <= hi]
        if s_:
            line.append(f'{lo if lo == hi else f"{lo}-{hi}"}w {sum(r["r"] for r in s_) / sum(r["p"] for r in s_):.2f}')
    rs = [r for r in rows if r["chip"] == chip]
    weeks_hit = sorted({r["best"] for r in rs}, key=lambda g: -sum(r["best"] == g for r in rs))
    print(f"{chip:8}", "  ".join(line), "| 'best later' weeks picked:", " ".join(f"GW{g} {sum(r['best'] == g for r in rs) / len(rs):.0%}" for g in weeks_hit[:4]))
rng = np.random.default_rng(0)
print("\nuncertainty (resampling whole start weeks), 80% range of the discount:")
for chip in ("bboost", "3xc", "freehit"):
    by = {t: [r for r in rows if r["chip"] == chip and r["t"] == t] for t in weeks}
    v = []
    for _ in range(2000):
        s_ = [r for t in rng.choice(weeks, len(weeks)) for r in by[t]]
        m = {k: sum(r[k] for r in s_) / len(s_) for k in ("pn", "rn", "pl", "rl")}
        if m["rn"] > 0:
            v.append((m["rl"] / m["pl"]) / (m["rn"] / m["pn"]))
    print(f"{chip:8} {np.percentile(v, 10):.2f} to {np.percentile(v, 90):.2f}  ({len(v) / 2000:.0%} of resamples usable)")

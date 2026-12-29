"""python scripts/free_hit.py TEAM_ID   (uses FPL_DATA_DIR ingest data) - which gameweek suits a Free Hit, and who to target.

For every remaining gameweek: the best eleven your budget can buy for that one week, what it adds over your own squad
(held still; for the current half-season also how many new players that eleven needs and what the chip is worth over
simply using your free transfers), the clubs most likely to win
and the highest projected players. Win chances are a Poisson reading of the model's expected goals for each match.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np
from scipy.stats import poisson
from fpl import chipplan, db, difficulty, optimiser, recommend, rules, service, tiers, valuation
from fpl.client import FPLClient
from fpl.squad import OVERRIDES, gw_context, load_squad

tid = int(sys.argv[1])
conn = db.connect()
boot, fx, summ, ready = service.load_ingested(conn)
ov = db.get_meta(conn, "overrides", {}) or {}
OVERRIDES.update(bank=ov.get("bank"), ft=ov.get("ft"), made=db.get_meta(conn, "made"))
_, nxt = gw_context(boot["events"])
players = {e["id"]: e for e in boot["elements"]}
clubs = {t["id"]: t["short_name"] for t in boot["teams"]}
squad = load_squad(FPLClient(), tid, boot)
mine = {p.element: p.sell_price for p in squad.picks}
scores = recommend.score_players(boot, fx, summ, ready, nxt, 38 - nxt + 1)
scores, _ = tiers.crowd_adjust(boot, scores, sorted(next(iter(scores.values())).by_gw))
ctx = difficulty.context(boot, fx, summ, nxt)
tt = difficulty.team_table(boot, fx, summ, nxt)
xp = lambda ids, g: valuation.squad_xp(players, scores, ids, g)
half_end = rules.SECOND_HALF_STARTS_GW - 1 if nxt < rules.SECOND_HALF_STARTS_GW else 38


def win_chance(team, opp, home):
    m = difficulty.match(ctx, tt, team, opp, home)
    k = np.arange(11)
    grid = np.outer(poisson.pmf(k, m["xgf"]), poisson.pmf(k, m["xga"]))
    return float(np.tril(grid, -1).sum())


cache: dict = {}
detail = {g: chipplan.freehit_value(players, scores, mine, squad.bank, g, nxt, half_end, squad.free_transfers, cache=cache)
          for g in range(nxt, half_end + 1)}
season: dict[int, float] = {}
rows = []
for g in range(nxt, 39):
    best = optimiser.solve(players, scores, [g], mine, squad.bank)["squad"]
    lu = valuation.lineup(players, scores, best, g)
    wins = []
    for f in (f for f in fx if f.get("event") == g):
        for team, opp, home in ((f["team_h"], f["team_a"], True), (f["team_a"], f["team_h"], False)):
            p = win_chance(team, opp, home)
            wins.append((p, clubs[team], clubs[opp], home))
            if g <= half_end:
                season[team] = season.get(team, 0.0) + p
    wins.sort(reverse=True)
    top = sorted(scores, key=lambda e: -scores[e].by_gw.get(g, 0.0))[:6]
    name = lambda e: f'{players[e]["web_name"]}{"(C)" if e == lu["captain"] else ""} {clubs[players[e]["team"]]} {scores[e].by_gw.get(g, 0.0):.1f}'
    d = detail.get(g)
    rows.append((g, lu["xp"], lu["xp"] - xp(mine, g), d and d["net"], len({f["team_h"] for f in fx if f.get("event") == g}) * 2))
    print(f'\nGW{g}: best XI {lu["xp"]:.1f} | over your squad held still {lu["xp"] - xp(mine, g):+.1f}'
          + (f' | {d["xi_new"]} new in XI | worth over using free transfers {d["net"]:+.1f}' if d else ""))
    print("  likeliest winners: " + ", ".join(f'{t} {"v" if h else "at"} {o} {p:.0%}' for p, t, o, h in wins[:5]))
    print("  top projections:   " + ", ".join(name(e) for e in top))
    print("  XI: " + ", ".join(name(p["id"]) for p in lu["xi"]))

half = range(nxt, half_end + 1)
total = lambda e: sum(scores[e].by_gw.get(g, 0.0) for g in half)
print(f"\nPlayers to target GW{nxt}-{half_end} (projected total, expected club wins, easy fixtures):")
for pos, label in ((1, "GK"), (2, "DEF"), (3, "MID"), (4, "FWD")):
    best = sorted((e for e in scores if players[e]["element_type"] == pos), key=lambda e: -total(e))[:5]
    rows_ = []
    for e in best:
        t = players[e]["team"]
        easy = [g for g in half for f in fx if f.get("event") == g and t in (f["team_h"], f["team_a"])
                and difficulty.match(ctx, tt, t, f["team_a"] if t == f["team_h"] else f["team_h"], t == f["team_h"])["mdr"] <= 2]
        rows_.append(f'{players[e]["web_name"]} {clubs[t]} £{players[e]["now_cost"] / 10:.1f} {total(e):.1f}pts '
                     f'{season.get(t, 0):.1f}w easy:{",".join(map(str, easy)) or "-"}{" *yours" if e in mine else ""}')
    print(f"  {label}: " + " | ".join(rows_))
print(f"\nMost expected wins GW{nxt}-{half_end}: "
      + ", ".join(f"{clubs[t]} {w:.1f}" for t, w in sorted(season.items(), key=lambda x: -x[1])[:8]))
for label, a, b in ((f"GW{nxt}-{half_end}", nxt, half_end), (f"GW{half_end + 1}-38", half_end + 1, 38)):
    part = [r for r in rows if a <= r[0] <= b]
    if part:
        print(f"{label}: highest best XI GW{max(part, key=lambda r: r[1])[0]}, biggest lift over your squad GW{max(part, key=lambda r: r[2])[0]}")

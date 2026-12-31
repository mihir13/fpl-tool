"""Chip planner: when to play each chip you still hold, judged by what it does to your rank, not just your points.

A chip is worth your own gain minus what the field gains from chips that same week: if a third of managers Bench Boost in a week,
the field average rises and your boost counts for less. So for chip c in gameweek g:
    relative value = my gain(c, g) - P(a random manager plays c in g) x field gain(c, g)
My gain comes from valuation.py with your actual squad (Bench Boost = bench points, Triple Captain = one extra captain score,
Free Hit = what the best one-week squad adds over using your free transfers, Wildcard = best squad over the window minus yours).
The field is modelled from `chip_plays` in the game data: how many managers have already used each chip this half, how fast the
rest have been using them, and the deadline rush (unused first-half chips vanish at the GW19 deadline). The field's gain is measured
on the 'template' squad (the most-owned players), which is what the average manager holds.
"""
from __future__ import annotations

import numpy as np
from scipy.optimize import linear_sum_assignment

from . import chips as chipmod, optimiser, rules, valuation

SURGE = (1.5, 2.5, 4.0)       # hazard multiplier in the last three gameweeks before the half's chips expire (assumption)
MAX_HAZARD = 0.6
# Triple Captain play rate follows how good the best captain looks (GW4-12: correlation 0.76 between the week's top projected
# points and the rate; slope 1.3 per point, 0.8 without the one extreme week; n=9, so the conservative figure is used).
TC_SLOPE, TC_REF = 0.8, 5.8
PATH_SECONDS = 2.0            # solver time for each free transfer path; a Free Hit comparison needs two per gameweek
FT_VALUE = 1.0                # as strategy.FT_VALUE: what a free transfer still banked is worth
FUTURE_DISCOUNT = 0.85        # a better week later is uncertain. scripts/chip_wait.py (GW6-12): Bench Boost 0.77 (80% range
                              # 0.65-0.91), Triple Captain 0.64 (0.31-1.17), Free Hit untestable without past team news. Too thin to move it.
FIELD_CHIPS = ("freehit", "bboost", "3xc")   # a Wildcard rebuilds a squad for good; no clean week-specific field effect


def wildcard_gain(players, scores, picks0, bank0, squad, win, ft, value) -> float:
    """A Wildcard squad against making no transfer that week. Both then use their free transfers from the second week:
    your squad with one more banked, the Wildcard squad with the same number (a Wildcard week earns none)."""
    kept = {e: picks0.get(e, players[e]["now_cost"]) for e in squad}
    left = bank0 + sum(picks0.values()) - sum(kept.values())
    mine, _, _ = optimiser.free_transfers_path(players, scores, picks0, bank0, win[1:],
                                               min(ft + 1, rules.MAX_BANKED_FREE_TRANSFERS), FT_VALUE)
    mine[win[0]] = set(picks0)
    theirs, _, _ = optimiser.free_transfers_path(players, scores, kept, left, win[1:], ft, FT_VALUE)
    theirs[win[0]] = set(squad)
    return sum(value(theirs[g], [g]) - value(mine[g], [g]) for g in win)


def freehit_value(players, scores, picks0, bank0, g, gw0, half_end, ft, squad=None, cache: dict | None = None,
                  fixed: dict | None = None) -> dict | None:
    """What a Free Hit in gameweek g is worth over simply using your free transfers. A week your transfers can nearly reach
    anyway is worth little however high it scores; one that is many players away from your squad is worth more.
    "Without": free transfers planned over the weeks around g. "With": the same, but g takes no transfer, earns none and
    fields the one-week squad (built from what you hold by then; pass `squad` to value a particular one).
    The weeks run from gw0 (at most five before g) to at least five later or two after g, inside the half."""
    start = max(gw0, g - 5)
    weeks = list(range(start, min(half_end, max(g + 2, start + 5)) + 1))
    cache = {} if cache is None else cache

    def path(ws):
        key = tuple(ws)
        if key not in cache:
            cache[key] = optimiser.free_transfers_path(players, scores, picks0, bank0, ws, ft, FT_VALUE, time_limit=PATH_SECONDS,
                                                       fixed=fixed)
        return cache[key]

    xp = lambda ids, w: valuation.squad_xp(players, scores, ids, w)
    base, _, base_end = path(weeks)
    other, moves, end = path([w for w in weeks if w != g])
    held, bank = dict(picks0), bank0
    for m in (m for m in moves if m["gw"] < g):
        bank += held.pop(m["out"]) - players[m["in"]]["now_cost"]
        held[m["in"]] = players[m["in"]]["now_cost"]
    if squad is None:
        sol = optimiser.solve(players, scores, [g], held, bank)
        if not sol:
            return None
        squad = sol["squad"]
    here = xp(squad, g)
    xi = {p["id"] for p in valuation.lineup(players, scores, squad, g)["xi"]}
    net = sum(xp(other[w], w) - xp(base[w], w) for w in weeks if w != g) + here - xp(base[g], g) + FT_VALUE * (end - base_end)
    return {"net": net, "squad": list(squad), "weeks": weeks, "base": base, "base_moves": path(weeks)[1], "other": other,
            "moves": moves, "ft_end": end, "base_end": base_end,
            "week_gain": round(here - xp(picks0, g), 2),      # over your squad as it is today
            "ft_gap": round(here - xp(base[g], g), 2),        # over the squad your free transfers reach by then
            "xi_new": len(xi - set(picks0)), "xi_short": len(xi - set(base[g]))}


def bench_boost_value(players, scores, picks0, bank0, g, gw0, ft, cache: dict | None = None, fixed: dict | None = None) -> float:
    """What a Bench Boost in gameweek g adds, once your free transfers have been spent on the bench for it. Compares the best
    free-transfer plan up to g that plays the chip in g with the best plan that does not: the gain includes any points the
    starting eleven gives up to build the bench. Week gw0's own transfers are already made, so g = gw0 is your bench as it stands."""
    if g <= gw0:
        lu = valuation.lineup(players, scores, picks0, g)
        return round(sum(p["xp"] for p in lu["bench"]), 2)
    weeks = list(range(gw0, g + 1))
    cache = {} if cache is None else cache

    def path(bench):
        key = (tuple(weeks), bench)
        if key not in cache:
            cache[key] = optimiser.free_transfers_path(players, scores, picks0, bank0, weeks, ft, FT_VALUE, time_limit=PATH_SECONDS,
                                                       bench_gws={g} if bench else set(), fixed=fixed)
        return cache[key]

    plain, _, plain_end = path(False)
    boosted, _, boosted_end = path(True)
    xp = lambda ids, w, chip=None: valuation.squad_xp(players, scores, ids, w, chip)
    got = sum(xp(boosted[w], w, "bboost" if w == g else None) for w in weeks) + FT_VALUE * boosted_end
    return round(got - sum(xp(plain[w], w) for w in weeks) - FT_VALUE * plain_end, 2)


def timeline(players, scores, avail, picks0, bank0, gw, half_end, horizon, value, ft: int = 1, info: dict | None = None,
             fixed: dict | None = None):
    """My gain from each available chip in every gameweek gw..half_end. Returns (timeline, solutions).
    `info`, if given, receives the Free Hit detail per gameweek (see freehit_value)."""
    paths: dict = {}
    tl: dict[str, dict[int, float]] = {c: {} for c in avail}
    sols: dict[tuple[str, int], list[int]] = {}
    for g in range(gw, half_end + 1):
        lu = valuation.lineup(players, scores, picks0, g)
        if "bboost" in avail:
            tl["bboost"][g] = bench_boost_value(players, scores, picks0, bank0, g, gw, ft, paths,
                                                {w: m for w, m in (fixed or {}).items() if w <= g})
        if "3xc" in avail:
            tl["3xc"][g] = round(max((p["xp"] for p in lu["xi"]), default=0), 2)
        if "freehit" in avail:
            v = freehit_value(players, scores, picks0, bank0, g, gw, half_end, ft, cache=paths)
            if v:
                sols[("freehit", g)] = v["squad"]
                tl["freehit"][g] = round(v["net"], 2)
                if info is not None:
                    info[g] = {k: v[k] for k in ("week_gain", "ft_gap", "xi_new", "xi_short")}
        if "wildcard" in avail and g <= min(half_end, gw + 7):
            win = list(range(g, min(38, g + horizon - 1) + 1))
            sol = optimiser.solve(players, scores, win, picks0, bank0)
            if sol:
                sols[("wildcard", g)] = sol["squad"]
                tl["wildcard"][g] = round(wildcard_gain(players, scores, picks0, bank0, sol["squad"], win, ft, value), 2)
    return tl, sols


def template_squad(boot) -> dict[int, int]:
    """The 'average manager' squad: a bench of the most-owned cheap players (GK <= 4.5m, others <= 5.0m, like most managers),
    then the most-owned players for the rest, at most 3 per club. {id: price}."""
    need = {1: 2, 2: 5, 3: 5, 4: 3}
    els = [e for e in boot["elements"] if e.get("status") != "u"]
    own = lambda e: -float(e.get("selected_by_percent") or 0)
    picked, per_club = {}, {}

    def take(e):
        pos = e["element_type"]
        if need[pos] and per_club.get(e["team"], 0) < rules.MAX_PER_TEAM and e["id"] not in picked:
            picked[e["id"]] = e["now_cost"]
            need[pos] -= 1
            per_club[e["team"]] = per_club.get(e["team"], 0) + 1
            return True
        return False

    next((e for e in sorted((e for e in els if e["element_type"] == 1 and e["now_cost"] <= 45), key=own) if take(e)), None)
    n = 0
    for e in sorted((e for e in els if e["element_type"] != 1 and e["now_cost"] <= 50), key=own):
        if n < 3 and take(e):
            n += 1
    for e in sorted(els, key=own):
        take(e)
    return picked


def gw_shape(fixtures: list[dict], gws: list[int]) -> dict[int, dict]:
    """Clubs with a double / no fixture in each gameweek (none are scheduled yet when the list is regular)."""
    out = {g: {} for g in gws}
    for f in fixtures:
        if f.get("event") in out:
            for t in (f["team_h"], f["team_a"]):
                out[f["event"]][t] = out[f["event"]].get(t, 0) + 1
    return {g: {"doubles": sum(1 for n in c.values() if n > 1), "blanks": max(0, 20 - len(c))} for g, c in out.items()}


EVENT_BOOST = 8.0   # assumption: with every club doubling, ~9x as many managers play Bench Boost / Triple Captain; same for Free Hit in blanks


def field_use(boot, half: int, gws: list[int], half_end: int, shape: dict | None = None, top_xp: dict | None = None) -> dict:
    """Per chip: share already used this half, how fast the rest are playing it, and the expected share of ALL managers per gameweek."""
    N = int(boot.get("total_players") or 10_000_000)
    start = 1 if half == 1 else rules.SECOND_HALF_STARTS_GW
    done = [e for e in boot["events"] if start <= e["id"] <= half_end and e.get("finished")]
    out = {}
    for c in rules.CHIPS:
        played = {e["id"]: next((x["num_played"] for x in (e.get("chip_plays") or []) if x["chip_name"] == c), 0) for e in done}
        used = sum(played.values())
        # hazard = fraction of those still holding the chip who played it, averaged over the last six finished gameweeks
        hz, cum = [], 0
        for e in done:
            rem = max(N - cum, 1)
            hz.append(played[e["id"]] / rem)
            cum += played[e["id"]]
        base = float(np.mean(hz[-6:])) if hz else 0.02
        remaining = max(0.0, 1 - used / N)
        rate, r = {}, remaining
        for g in gws:
            k = g - (half_end - len(SURGE) + 1)
            sh = (shape or {}).get(g, {})
            ev = (sh.get("doubles", 0) if c in ("bboost", "3xc") else (sh.get("doubles", 0) + sh.get("blanks", 0)) if c == "freehit" else 0)
            boost = 1 + EVENT_BOOST * ev / 20
            if c == "3xc" and top_xp and g in top_xp:
                boost *= float(np.exp(np.clip(TC_SLOPE * (top_xp[g] - TC_REF), -1.0, 1.2)))
            h = min(MAX_HAZARD, base * boost * (SURGE[k] if 0 <= k < len(SURGE) else 1.0)) if g <= half_end else 0.0
            rate[g] = round(r * h, 4)
            r *= (1 - h)
        out[c] = {"used_share": round(used / N, 3), "remaining_share": round(remaining, 3), "base_hazard": round(base, 4),
                  "play_rate": rate, "unused_at_expiry": round(r, 3)}
    return out


def field_gain(players, scores, boot, bank_hint, gws, avail) -> dict:
    """What a manager holding the template squad gains from each chip in each gameweek (the field's side of the ledger)."""
    tmpl = template_squad(boot)
    bank = max(0, 1000 - sum(tmpl.values()))
    out: dict[str, dict[int, float]] = {c: {} for c in FIELD_CHIPS}
    for g in gws:
        lu = valuation.lineup(players, scores, tmpl, g)
        out["bboost"][g] = round(sum(p["xp"] for p in lu["bench"]), 2)
        out["3xc"][g] = round(max((p["xp"] for p in lu["xi"]), default=0), 2)
        if "freehit" in avail:
            sol = optimiser.solve(players, scores, [g], tmpl, bank, time_limit=5.0)    # the field's points that week
            out["freehit"][g] = round(valuation.squad_xp(players, scores, sol["squad"], g) - lu["xp"], 2) if sol else 0.0
    return out


def plan(players, scores, boot, avail, picks0, bank0, gw, value, horizon: int = 5, half_end: int | None = None,
         fixtures: list[dict] | None = None, ft: int = 1, fixed: dict | None = None) -> dict:
    half = chipmod.half_of(gw)
    half_end = half_end or (rules.SECOND_HALF_STARTS_GW - 1 if half == 1 else 38)
    gws = list(range(gw, half_end + 1))
    detail: dict = {}
    tl, sols = timeline(players, scores, avail, picks0, bank0, gw, half_end, horizon, value, ft, detail, fixed)
    shape = gw_shape(fixtures or [], gws)
    top = {g: max((sc.by_gw.get(g, 0.0) for sc in scores.values()), default=0.0) for g in gws}
    fu = field_use(boot, half, gws, half_end, shape, top)
    fg = field_gain(players, scores, boot, bank0, gws, avail)
    rows, rel = [], {}
    for c in avail:
        mine = tl.get(c, {})
        rl = {}
        for g in gws:
            if g not in mine:
                continue
            pr = fu[c]["play_rate"].get(g, 0.0) if c in FIELD_CHIPS else 0.0
            rl[g] = round(mine[g] - pr * fg.get(c, {}).get(g, 0.0), 2)
        rel[c] = rl
        if not rl:
            continue
        best_g = max(rl, key=rl.get)
        now = rl.get(gw, 0.0)
        later = max((v for g, v in rl.items() if g > gw), default=0.0) * FUTURE_DISCOUNT
        verdict = "Use now" if now >= later and now > 0.5 else (f"Wait for GW{best_g}" if best_g != gw else "Hold")
        rows.append({"chip": c, "label": chipmod.LABELS[c], "my_gain": mine, "field_play_rate": fu[c]["play_rate"] if c in FIELD_CHIPS else {},
                     "field_gain": fg.get(c, {}), "relative": rl, "best_gw": best_g, "best_value": rl[best_g],
                     "now": now, "verdict": verdict, "detail": detail if c == "freehit" else {}, "field": {k: v for k, v in fu[c].items() if k != "play_rate"}})
    # one chip per gameweek: best assignment of the chips you hold to distinct weeks (maximises total relative value)
    sched = []
    held = [r["chip"] for r in rows]
    if held:
        cost = np.array([[-rel[c].get(g, -1e3) for g in gws] for c in held])
        ri, ci = linear_sum_assignment(cost)
        sched = sorted(({"chip": held[i], "gw": gws[j], "value": rel[held[i]].get(gws[j], 0.0)} for i, j in zip(ri, ci)
                        if rel[held[i]].get(gws[j]) is not None), key=lambda s: s["gw"])
    when = {x["chip"]: x["gw"] for x in sched}
    for r in rows:   # one answer: what the schedule says (it already accounts for one chip per week)
        g = when.get(r["chip"])
        if g is not None:
            r["verdict"] = "Use now" if g == gw else f"Plan for GW{g}"
            r["plan_gw"] = g
    return {"half_end": half_end, "gws": gws, "chips": rows, "schedule": sched, "shape": shape}

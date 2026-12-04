"""Chip planner: when to play each chip you still hold, judged by what it does to your rank, not just your points.

A chip is worth your own gain minus what the field gains from chips that same week: if a third of managers Bench Boost in a week,
the field average rises and your boost counts for less. So for chip c in gameweek g:
    relative value = my gain(c, g) - P(a random manager plays c in g) x field gain(c, g)
My gain comes from valuation.py with your actual squad (Bench Boost = bench points, Triple Captain = one extra captain score,
Free Hit = best one-week squad minus yours, Wildcard = best squad over the window minus yours).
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
FUTURE_DISCOUNT = 0.85        # a better week later is uncertain. scripts/chip_wait.py (GW6-12): Bench Boost 0.77 (80% range
                              # 0.65-0.91), Triple Captain 0.64 (0.31-1.17), Free Hit untestable without past team news. Too thin to move it.
FIELD_CHIPS = ("freehit", "bboost", "3xc")   # a Wildcard rebuilds a squad for good; no clean week-specific field effect


def timeline(players, scores, avail, picks0, bank0, gw, half_end, horizon, value):
    """My gain from each available chip in every gameweek gw..half_end. Returns (timeline, solutions)."""
    tl: dict[str, dict[int, float]] = {c: {} for c in avail}
    sols: dict[tuple[str, int], list[int]] = {}
    for g in range(gw, half_end + 1):
        lu = valuation.lineup(players, scores, picks0, g)
        if "bboost" in avail:
            tl["bboost"][g] = round(sum(p["xp"] for p in lu["bench"]), 2)
        if "3xc" in avail:
            tl["3xc"][g] = round(max((p["xp"] for p in lu["xi"]), default=0), 2)
        if "freehit" in avail:
            sol = optimiser.solve(players, scores, [g], picks0, bank0)
            if sol:
                sols[("freehit", g)] = sol["squad"]
                tl["freehit"][g] = round(value(sol["squad"], [g]) - value(picks0, [g]), 2)
        if "wildcard" in avail and g <= min(half_end, gw + 7):
            win = list(range(g, min(38, g + horizon - 1) + 1))
            sol = optimiser.solve(players, scores, win, picks0, bank0)
            if sol:
                sols[("wildcard", g)] = sol["squad"]
                tl["wildcard"][g] = round(value(sol["squad"], win) - value(picks0, win), 2)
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
            sol = optimiser.solve(players, scores, [g], tmpl, bank, time_limit=5.0)
            out["freehit"][g] = round(valuation.squad_xp(players, scores, sol["squad"], g) - lu["xp"], 2) if sol else 0.0
    return out


def plan(players, scores, boot, avail, picks0, bank0, gw, value, horizon: int = 5, half_end: int | None = None,
         fixtures: list[dict] | None = None) -> dict:
    half = chipmod.half_of(gw)
    half_end = half_end or (rules.SECOND_HALF_STARTS_GW - 1 if half == 1 else 38)
    gws = list(range(gw, half_end + 1))
    tl, sols = timeline(players, scores, avail, picks0, bank0, gw, half_end, horizon, value)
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
                     "now": now, "verdict": verdict, "field": {k: v for k, v in fu[c].items() if k != "play_rate"}})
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

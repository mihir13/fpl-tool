"""One decision per page: what to do, how sure, what it does to your rank if it goes well or badly, and what would change it.

Every decision is returned in the same shape, drawn by FPL.decision() in static/app.js:
  {kicker, title, sure: {label, level}, lines: [text], outcomes: [{label, places, tone}], change, ...extras}
`level` is "high", "mid" or "low". `places` is a number of overall-rank places (positive = you move up).
The chip plan lives here too, so Home, Transfers and Planner read one answer about when to play each chip.
"""
from __future__ import annotations

import copy
import logging
import time

import numpy as np

from . import chips as chipmod, chipplan, montecarlo, rank as rankmod, recommend, tiers, valuation
from .squad import OVERRIDES, gw_context, load_squad
from .squad import stamp as squad_stamp

log = logging.getLogger(__name__)
TTL = 1800
_PLANS: dict = {}
BLANK, HAUL = 2, 10                 # a captain "blanks" at 2 points or fewer and "hauls" at 10 or more
NAMES = {"wildcard": "Wildcard", "freehit": "Free Hit", "bboost": "Bench Boost", "3xc": "Triple Captain"}


def _sure(level: str) -> dict:
    return {"level": level, "label": {"high": "Clear call", "mid": "Slight edge", "low": "Close call"}[level]}


def _level(value: float, mid: float, high: float) -> str:
    return "high" if value >= high else "mid" if value >= mid else "low"


def _scores(conn_data):
    boot, fixtures, summaries, ready = conn_data
    _cur, nxt = gw_context(boot["events"])
    scores = recommend.score_players(boot, fixtures, summaries, ready, nxt, 38 - nxt + 1)
    try:    # the same top-10k nudge as the Transfers page, so every page names the same chip weeks
        scores, _ = tiers.crowd_adjust(boot, scores, sorted(next(iter(scores.values())).by_gw))
    except Exception:
        log.exception("crowd signal unavailable")
    return scores


# ---------- chips ----------
def chip_plan(conn_data, client, team_id: int, gw: int | None = None, horizon: int = 5) -> dict:
    """chipplan.plan for your squad, cached: the Planner, Home and the Free Hit decision all read this."""
    boot, fixtures, _summaries, ready = conn_data
    _cur, nxt = gw_context(boot["events"])
    g0 = gw or nxt
    if not nxt <= g0 <= 38:
        raise ValueError(f"gw must be {nxt}-38")
    horizon = max(1, min(int(horizon), 10))
    key = (team_id, g0, horizon, ready, recommend.projections_at(), squad_stamp())
    hit = _PLANS.get(key)
    if hit and (recommend.PROJ["hold"] or time.time() - hit[0] < TTL):
        return copy.deepcopy(hit[1])
    players = {e["id"]: e for e in boot["elements"]}
    scores = _scores(conn_data)
    sq = load_squad(client, team_id, boot)
    picks0 = {p.element: p.sell_price for p in sq.picks}
    avail = chipmod.available_chips(sq.chips_used, g0)
    value = lambda picks, window, chip=None, chip_gw=None: valuation.window_xp(players, scores, picks, window, chip, chip_gw)
    stored = OVERRIDES.get("planned")
    stored = stored if stored and stored["team"] == team_id else {}
    chip_at = {g: c for c, g in (stored.get("chips") or {}).items()}
    fixed: dict = {}
    for t in stored.get("transfers") or []:          # transfers you have planned: a Bench Boost is built around them, not around ones you would not make
        g = int(t["gw"])
        if g > g0 and chip_at.get(g) not in ("freehit", "wildcard"):
            fixed.setdefault(g, []).append((int(t["out"]), int(t["in"])))
    out = chipplan.plan(players, scores, boot, avail, picks0, sq.bank, g0, value, horizon, fixtures=fixtures, ft=sq.free_transfers,
                        fixed=fixed or None)
    out["saved_chips"] = {c: g for c, g in (stored.get("chips") or {}).items() if c in avail and g >= g0}
    out["gw"], out["available"] = g0, avail
    out["used"] = sorted(({"chip": c["name"], "gw": c["event"]} for c in sq.chips_used if chipmod.half_of(c["event"]) == chipmod.half_of(g0)), key=lambda c: c["gw"])
    try:
        field = rankmod.context(boot, conn_data[2], client, team_id)
        out["ranks_per_point"] = round(field.ranks_per_point) if field.rank else None
    except Exception:
        log.exception("rank model unavailable")
        out["ranks_per_point"] = None
    if len(_PLANS) > 16:
        _PLANS.clear()
    _PLANS[key] = (time.time(), copy.deepcopy(out))
    return out


def _runner_up(row: dict, week: int) -> tuple[int | None, float]:
    """The next best week for a chip and how far behind `week` it is."""
    rest = {int(g): v for g, v in row["relative"].items() if int(g) != week}
    if not rest:
        return None, 0.0
    g = max(rest, key=rest.get)
    return g, row["relative"].get(week, row["relative"].get(str(week), 0.0)) - rest[g]


def _places(value: float, per_point) -> int | None:
    return round(value * per_point) if per_point else None


def chip(plan: dict) -> dict | None:
    """Planner: which chip, if any, this week, and otherwise which comes next."""
    sched = plan.get("schedule") or []
    if not sched:
        return None
    gw, rows = plan["gw"], {r["chip"]: r for r in plan["chips"]}
    first = sched[0]
    row, week = rows[first["chip"]], first["gw"]
    other, gap = _runner_up(row, week)
    value = first["value"]
    name = NAMES[first["chip"]]
    now = week == gw
    lines = [f"{name} is worth about {value:+.1f} points against the field in GW{week}."]
    if other is None:
        lines.append(f"This is its last week: it expires after GW{plan['half_end']}.")
    later = [f"{NAMES[x['chip']]} GW{x['gw']}" for x in sched[1:]]
    if later:
        lines.append("After that: " + ", ".join(later) + ".")
    if other is None:
        change = "There is no other week left for it."
    elif gap < 0:
        change = (f"GW{other} scores {-gap:.1f} higher on its own, but the week is taken by another chip: "
                  "only one chip can be played per gameweek.")
    else:
        change = f"GW{other} is {gap:.1f} behind. A double or blank gameweek, or an injury in your squad, could move it."
    places = _places(value, plan.get("ranks_per_point"))
    differs = [f"{NAMES[c]} GW{g}" for c, g in (plan.get("saved_chips") or {}).items()
               if next((x["gw"] for x in sched if x["chip"] == c), g) != g]
    if differs:
        change += " Your saved plan has " + ", ".join(differs) + ", so it differs from this."
    return {"kicker": f"Chips · GW{gw}", "title": f"Play {name} this week" if now else f"No chip this week: {name} in GW{week}",
            "sure": {"level": "high", "label": "Use it or lose it"} if other is None and now else _sure(_level(gap, 0.5, 2.0)), "lines": lines,
            "outcomes": [{"label": "Worth on average", "places": places, "tone": "good" if places >= 0 else "bad"}] if places is not None else [],
            "change": change + f" Unused chips expire after GW{plan['half_end']}.", "chip": first["chip"], "week": week, "now": now}


def freehit(plan: dict) -> dict | None:
    """Transfers: Free Hit this week, or keep it."""
    row = next((r for r in plan["chips"] if r["chip"] == "freehit"), None)
    if not row:
        return None
    gw = plan["gw"]
    week = row.get("plan_gw") or row["best_gw"]
    now_value = row["now"]
    best = row["relative"].get(week, row["relative"].get(str(week), 0.0))
    detail = row.get("detail") or {}
    here = detail.get(gw) or detail.get(str(gw))
    lines = [f"This week it adds {now_value:+.1f} points over simply using your free transfers."
             + (f" {here['xi_new']} of the best eleven are not in your squad." if here else "")]
    if week != gw:
        lines.append(f"The plan keeps it for GW{week} ({best:+.1f}).")
    other, gap = _runner_up(row, week)
    if week == gw:
        change = f"GW{other} is {gap:.1f} behind." if other else "There is no other week left for it."
        margin = gap
    else:
        margin = best - now_value
        change = f"Play it now only if this week gets {max(margin, 0):.1f} points more attractive, for example if several of your players are ruled out."
    places = _places(now_value, plan.get("ranks_per_point"))
    return {"kicker": f"Free Hit · GW{gw}", "title": "Play your Free Hit" if week == gw else f"Keep your Free Hit for GW{week}",
            "sure": {"level": "high", "label": "Use it or lose it"} if week == gw and other is None else _sure(_level(margin, 0.5, 2.0)), "lines": lines,
            "outcomes": [{"label": "Playing it now, on average", "places": places, "tone": "good" if places >= 0 else "bad"}] if places is not None else [],
            "change": change, "week": week, "now": week == gw}


# ---------- transfers ----------
def _chip_notes(strat: dict) -> list[str]:
    """What the transfer figures assume about chips still to come."""
    whose = lambda w: "in your plan" if w["saved"] else "the chip plan suggests"
    out = []
    if w := strat.get("freehit_week"):
        out.append(f"GW{w['gw']} is left out, for the Free Hit {whose(w)}: your own squad does not play that week.")
    if w := strat.get("bench_week"):
        out.append(f"Your bench counts in GW{w['gw']}, for the Bench Boost {whose(w)}.")
    for m in strat.get("planned_later") or []:
        out.append(f"Your planned GW{m['gw']} move, {m['out_name']} → {m['in_name']}, is assumed.")
    return out


CLOSE = 2.0           # points over the window: two options nearer than this cannot be told apart


def _net(s: dict) -> float:
    return s.get("pts_score", s["score"])


def _moves(s: dict) -> str:
    return " and ".join(f"{m['out_name']} → {m['in_name']}" for m in s["moves"]) if len(s["moves"]) < 3 else f"{len(s['moves'])} transfers"


def advice(strat: dict) -> dict:
    """The one transfer answer Home, the Transfers card and its Suggestions all give: {"pick", "stay", "mine", "gap", "better"}.
    With a chip in the plan the options are the ones that use it. `mine` is your own plan, scored on the same terms; the pick is only
    called better than it when it is CLOSE or more points ahead."""
    options = strat["strategies"]
    if not strat.get("chip_mode"):
        options = [x for x in options if x["kind"] != "chip"] or options
    pick = options[0]
    stay = next((x for x in options if not x["moves"]), None)
    mine = next((x for x in options if x.get("mine")), None)
    gap = round(_net(pick) - _net(mine), 1) if mine else None
    return {"options": options, "pick": pick, "stay": stay, "mine": mine, "gap": gap,
            "better": bool(mine) and pick is not mine and gap >= CLOSE}


def transfer(strat: dict, sims: dict | None, hit_margin: float) -> dict:
    """Transfers: the best move this week, or how your own plan compares with it once you have one."""
    a = advice(strat)
    options, move, mine = a["options"], a["pick"], a["mine"]
    odds = {o["id"]: o for o in (sims or {}).get("options", [])} if not strat.get("chip_mode") else {}
    gw, last = strat["gw"], strat["horizon"][1]
    ft = strat["free_transfers"]
    span = f"GW{gw}–{last}"
    base = _net(a["stay"]) if a["stay"] else 0.0
    net = lambda s: _net(s) - base                    # against making no transfer (with the same chip played, if one is)
    outcomes, lines, note = [], [], ""
    after = lambda s: f" after the −{s['hit']} hit." if s["hit"] else "."
    flagged = lambda s: "Do not make it if " + ", ".join(m["in_name"] for m in s["moves"]) + " is flagged or looks likely to be benched. Check team news close to the deadline."
    if mine and not a["better"]:
        title = "Your plan holds up: " + _moves(mine)
        lines.append(f"{net(mine):+.1f} points over {span} against making no transfer" + after(mine))
        rival = move if move is not mine else max((x for x in options if x is not mine and x["moves"]), key=_net, default=None)
        lead = _net(rival) - _net(mine) if rival else -99.0
        if lead > 0:
            lines.append(f"{_moves(rival)} projects {lead:.1f} more over those weeks: too close to call, so there is no reason to change.")
        elif rival:
            lines.append(f"The next best, {_moves(rival)}, is {-lead:.1f} behind.")
        sure = {"level": "high", "label": "Good plan"} if lead <= -CLOSE else {"level": "mid", "label": "As good as any"}
        change = flagged(mine)
        return {"kicker": f"Transfers · GW{gw}", "title": title, "sure": sure, "lines": lines + _chip_notes(strat), "outcomes": [], "outcome_note": "",
                "change": change, "has_moves": False, "apply": None, "verdict": "keep"}
    if move["moves"]:
        o = odds.get(move["id"])
        title = _moves(move) if len(move["moves"]) < 3 else f"Make {_moves(move)}"
        if len(move["moves"]) >= 3:
            lines.append(", ".join(f"{m['out_name']} → {m['in_name']}" for m in move["moves"]) + ".")
        if mine:
            lines.append(f"{a['gap']:.1f} points better over {span} than your plan ({_moves(mine)}).")
        lines.append(f"{net(move):+.1f} points over {span} against making no transfer" + after(move))
        if o:
            p = o["p_beat_roll"]
            lines.append(f"It beats making no transfer in {round(p * 100)}% of simulations.")
            level = _level(p, 0.55, 0.65)
            outcomes = [{"label": "If it goes well", "places": o["gain_p90"], "tone": "good"},
                        {"label": "If it goes badly", "places": o["gain_p10"], "tone": "bad"}]
        else:
            level = _level(net(move), 1.5, 4.0)
        rival = max((x for x in options if x is not move and x["moves"] and not x.get("thin")), key=_net, default=None)
        if rival and _net(move) - _net(rival) < CLOSE:           # clearly worth doing something, but not clearly this
            lines.append(f"{_moves(rival)} is about as good: the two are too close to call.")
            level = "mid" if level == "high" else level
        sure = _sure(level)
        close = max((x for x in options if x.get("thin") and _net(x) > _net(move)), key=_net, default=None)
        if close:
            lines.append(f"Taking a −{close['hit']} hit instead adds only {_net(close) - _net(move):.1f} points: not worth it.")
        change = flagged(move)
    else:
        alt = max((x for x in options if x["moves"]), key=_net, default=None)
        title = "Keep your transfer" if ft else "Make no transfer"
        if mine:
            lines.append(f"{a['gap']:.1f} points better over {span} than your plan ({_moves(mine)}).")
        if alt:
            n = net(alt)
            lines.append(f"Closest alternative: {_moves(alt)}, {n:+.1f} points over {span}" + after(alt))
            free = max((net(x) for x in options if not x["hit"]), default=0.0)
            needed = max(free, 0.0) + hit_margin * alt["hit"] / 4 if alt["hit"] else 0.0
            short = max(needed - n, -n, 0.0)
            sure = _sure(_level(short, 0.5, 2.0))
            change = (f"That move would need about {short:.1f} more points of advantage to be worth it." if short > 0
                      else "The alternative is level on points; keeping the transfer is worth as much.")
        else:
            sure, change = _sure("high"), "An injury or suspension in your squad would change this."
        lines.append(f"You have {ft} free transfer{'s' if ft != 1 else ''}." if ft else "You have no free transfer, so any move costs 4 points.")
    return {"kicker": f"Transfers · GW{gw}", "title": title, "sure": sure, "lines": lines + _chip_notes(strat), "outcomes": outcomes,
            "outcome_note": f"Overall rank places against making no transfer, over {span}." if outcomes else "", "change": change,
            "has_moves": bool(move["moves"]), "apply": move["apply"] if move["moves"] else None, "verdict": "change" if mine else "new"}


# ---------- captain ----------
def captain(conn_data, client, team_id: int, gw: int, xi: list[int], current: int | None = None,
            sims: int = montecarlo.SIMS, chip: str | None = None) -> dict:
    """Pick Team: who to captain from this eleven, and what happens to your rank when they haul or blank.

    The same simulated futures are used for every candidate. The field captains too (effective ownership), so a popular
    captain who blanks costs less than an unusual one."""
    boot, fixtures, summaries, ready = conn_data
    _cur, nxt = gw_context(boot["events"])
    if not nxt <= gw <= 38:
        raise ValueError(f"gw must be {nxt}-38")
    players = {e["id"]: e for e in boot["elements"]}
    xi = list(dict.fromkeys(int(i) for i in xi))
    if len(xi) != 11 or any(i not in players for i in xi):
        raise ValueError("xi must be 11 different players")
    # the same projections as the pitch you are picking from (no top-10k nudge), so the box, rows and vice agree
    scores = recommend.score_players(boot, fixtures, summaries, ready, nxt, 38 - nxt + 1)
    xp = lambda i: scores[i].by_gw.get(gw, 0.0)
    ranked = sorted(xi, key=lambda i: -xp(i))
    options = ranked[:4]
    if current in xi and current not in options:
        options.append(current)
    try:
        field = rankmod.context(boot, summaries, client, team_id)
        field = field if field.rank else None
    except Exception:                                            # the call still stands without rank figures
        log.exception("rank model unavailable")
        field = None
    own = rankmod.own(boot)
    eo = rankmod.effective_ownership(boot, scores, gw)
    pids = set(xi) | {p for p, v in own.items() if v >= 0.004}
    pmfs = montecarlo.player_pmfs(boot, fixtures, summaries, nxt, pids, [gw], recommend.projections_at())
    draws = montecarlo.draw(pmfs, sims, info=montecarlo.fixture_info(boot, fixtures, {gw}))
    zero = np.zeros(sims)
    pts = lambda i: draws.get((i, gw), zero)
    scale = rankmod.cached_scale(boot, summaries)
    level = scale * sum(own[p] * xp(p) for p in own if p in scores)                       # the average manager's expected score
    captained = sum(eo[p] * xp(p) for p in eo if p in scores) or 1.0
    field_pts = zero.copy()
    for p, w in eo.items():
        if (p, gw) in draws:
            field_pts += level / captained * w * draws[(p, gw)]
    extra = 2 if chip == "3xc" else 1                                  # what the armband adds on top of the normal score
    base = sum(xp(i) for i in xi) + extra * xp(ranked[0])
    shrink = -(1 - rankmod.EDGE_SHRINK) * (base - float(field_pts.mean()))
    eleven = sum((pts(i) for i in xi), zero.copy())
    top = None
    try:
        top = tiers.holdings(boot)
    except Exception:
        log.exception("top-10k captaincy unavailable")
    rows = {}
    for i in options:
        moved = None
        if field:
            after = montecarlo.N_RANK(field, (field.total + eleven + extra * pts(i) + shrink - (field.mean + field_pts)) / field.sd)
            moved = field.rank - after                                                      # places up from where you are now
        usual = float(np.median(moved)) if field else 0.0      # a typical week with this captain, whatever they do
        mid = lambda mask: int(np.median(moved[mask]) - usual) if field and mask.sum() >= 20 else None
        rows[i] = {"id": i, "name": players[i]["web_name"], "xp": round(xp(i), 2), "p_play": round(scores[i].p_play, 2),
                   "haul": round(float((pts(i) >= HAUL).mean()), 3), "typical": int(usual) if field else None,
                   "if_haul": mid(pts(i) >= HAUL), "if_blank": mid(pts(i) <= BLANK),
                   "top10k": round((top.get("cap") or {}).get(i, 0.0) * 100) if top and top.get("cap") else None}
    pick = valuation.captain_of(players, [{"id": i, "xp": xp(i)} for i in xi])      # the name every page gives
    alt = next(i for i in ranked if i != pick)
    gap = xp(pick) - xp(alt)
    beats = float((pts(pick) > pts(alt)).mean() + 0.5 * (pts(pick) == pts(alt)).mean())
    p, a = rows[pick], rows[alt]
    lines = [f"Projects {p['xp']:.1f} points against {a['xp']:.1f} for {a['name']}, and outscores them in {round(beats * 100)}% of simulations."]
    if gap < 0:
        lines.insert(0, f"{a['name']} projects slightly more, but that is too close to call. More managers own {p['name']}, so a blank costs you less.")
    if p["top10k"] is not None:
        lines.append(f"{p['top10k']}% of the top 10k captained them in GW{top['gw']}.")
    outcomes = [{"label": f"If they score {HAUL}+ ({round(p['haul'] * 100)}%)", "places": p["if_haul"], "tone": "good"},
                {"label": f"If they blank ({BLANK} or fewer)", "places": p["if_blank"], "tone": "bad"}]
    change = f"If {p['name']} is ruled out or benched, captain {a['name']}. Make them your vice-captain."
    if p["p_play"] < 0.9:
        change = f"{p['name']} is not certain to play ({round(p['p_play'] * 100)}%). " + change
    return {"kicker": f"Captain · GW{gw}", "title": f"Captain {p['name']}", "sure": _sure(_level(gap, 0.3, 1.0)), "lines": lines,
            "outcomes": [o for o in outcomes if o["places"] is not None],
            "outcome_note": f"Overall rank places against a typical week for you with {p['name']} as captain.", "change": change,
            "pick": pick, "vice": alt, "options": [rows[i] for i in options]}

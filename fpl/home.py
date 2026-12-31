"""Home dashboard: 'what do I do this gameweek?' in one payload."""
from __future__ import annotations

import json
import logging
import time
from types import SimpleNamespace

from . import cards as ycards, chips as chipmod, decide, live as livemod, myteam, recommend, strategy, timing, valuation, workflow
from .pitch import POS, _pflag, team_fixtures
from .squad import gw_context, load_squad, standing
from .squad import stamp as squad_stamp

log = logging.getLogger(__name__)
_CACHE: dict = {}      # strategy search is the slow part (~4 s); reuse it for a few minutes
CACHE_TTL = 1800

STATUS = {"a": "Available", "d": "Doubtful", "i": "Injured", "s": "Suspended", "u": "Unavailable", "n": "Not in squad"}


def status(conn_data_boot: dict, conn=None) -> dict:
    """Light payload for the top bar: next deadline and data freshness (no team needed)."""
    boot = conn_data_boot
    cur, nxt = gw_context(boot["events"])
    ev = {e["id"]: e for e in boot["events"]}
    return {"current_gw": cur, "next_gw": nxt, "deadline": ev[nxt]["deadline_time"] if nxt in ev else None}


def build(conn_data, client, team_id: int, last_ingest=None, light: bool = False,
          saved: dict | None = None) -> dict:
    boot, fixtures, summaries, ready_gw = conn_data
    cur, nxt = gw_context(boot["events"])
    players = {e["id"]: e for e in boot["elements"]}
    teams = {t["id"]: t for t in boot["teams"]}
    events = {e["id"]: e for e in boot["events"]}
    squad = load_squad(client, team_id, boot)
    hist = client.history(team_id)
    hrows = {r["event"]: r for r in hist["current"]}
    scores = recommend.score_players(boot, fixtures, summaries, ready_gw, nxt, 5)
    tf = team_fixtures(fixtures, teams, nxt)

    def fx(pid):
        return [{"opp": f["opp"], "home": f["home"], "fdr": f["fdr"], "kickoff": f["kickoff"]}
                for f in tf.get(players[pid]["team"], [])]

    live = None
    if cur >= 1 and not events[cur]["finished"]:
        try:
            live = livemod.build(conn_data, client, team_id, cur)
        except Exception:                      # live data is a bonus; never break the dashboard
            live = None
    last = None
    if cur in hrows:
        r = hrows[cur] if events[cur]["finished"] else standing(client, team_id, hrows[cur], live and live["gross"])
        last = {"gw": cur, "points": r["points"], "net": r["points"] - r["event_transfers_cost"],
                "rank": r.get("rank"), "overall_rank": r.get("overall_rank"), "total": r.get("total_points"),
                "average": events[cur].get("average_entry_score"), "finished": bool(events[cur]["finished"]),
                "prev_overall_rank": (hrows.get(cur - 1) or {}).get("overall_rank")}

    saved = saved or {}
    moves, chip = planned(saved.get("plan"), nxt, squad, players)              # what you already decided for this gameweek
    side = _side(squad, moves, chip, players, scores, nxt)
    alerts, pflags = [], []
    for pk in squad.picks:
        f = _pflag(players[pk.element])
        if f["dir"]:
            p = players[pk.element]
            pflags.append({"id": p["id"], "name": p["web_name"], "team": teams[p["team"]]["short_name"],
                           "dir": f["dir"], "eta": f["eta"]})
    for pk in side.picks:
        p = players[pk.element]
        st = p.get("status", "a")
        chance = p.get("chance_of_playing_next_round")
        if st != "a" or p.get("news") or (chance is not None and chance < 100):
            alerts.append({"id": p["id"], "name": p["web_name"], "team": teams[p["team"]]["short_name"],
                           "status": st, "status_label": STATUS.get(st, st), "chance": chance,
                           "news": p.get("news") or "", "starter": pk.position <= 11,
                           "severe": st in ("i", "s", "u") or (chance is not None and chance <= 25)})
    alerts.sort(key=lambda a: (not a["severe"], not a["starter"]))

    picked = ((saved.get("lineup") or {}).get(str(nxt)) or {}).get("c")        # captain chosen on Pick Team, if any
    picked = picked if picked in {k.element for k in side.picks} and picked in scores else None
    xi = valuation.lineup(players, scores, {k.element for k in side.picks}, nxt, chip)["xi"]
    pick = valuation.captain_of(players, xi)                                   # the same name as Pick Team
    armband = picked or pick
    xp_of = {p["id"]: p["xp"] for p in xi}
    caps = []
    for pid in ([pick] if pick else []) + [i for i in sorted(xp_of, key=lambda i: -xp_of[i]) if i != pick][:2]:
        xp = xp_of[pid]
        p = players[pid]
        caps.append({"id": pid, "name": p["web_name"], "team": teams[p["team"]]["short_name"], "xp": round(xp, 1),
                     "fixtures": fx(pid), "current": pid == armband})

    call = None
    blanks = [players[k.element]["web_name"] for k in squad.picks[:11] if not tf.get(players[k.element]["team"])]
    doubles = [players[k.element]["web_name"] for k in squad.picks if len(tf.get(players[k.element]["team"], [])) > 1]

    if light:       # current state only: no strategy search, so Home loads instantly
        used = [{"name": c["name"], "event": c["event"]} for c in squad.chips_used]
        strat = {"chips_available": chipmod.available_chips(used, nxt)}
        rec = wf = steps = None
        steps = {"steps": [], "todo": 0, "headline": ""}
    else:
        mine = saved.get("plan") or {}                    # the search the Transfers page runs, so both give one answer
        key = (team_id, nxt, squad.free_transfers, squad.bank, tuple(k.element for k in squad.picks), squad_stamp(),
               json.dumps([mine.get("transfers") or [], mine.get("chips") or []], sort_keys=True))
        hit = _CACHE.get(key)
        if hit and (recommend.PROJ["hold"] or time.time() - hit[0] < CACHE_TTL):
            strat, wf = hit[1], hit[2]
        else:
            strat = strategy.build(conn_data, client, team_id, nxt, mine.get("transfers"), mine.get("chips"), 5)
            wf = None
            _CACHE.clear()
            _CACHE[key] = (time.time(), strat, wf)
        top = strat["strategies"][0]
        rec = {"label": top["label"], "why": top["why"], "score": top["score"], "kind": top["kind"], "chip": top.get("chip"),
               "moves": top["moves"], "hit": top["hit"], "apply": top["apply"], "id": top["id"],
               "alternatives": [{"label": s["label"], "score": s["score"], "why": s["why"], "id": s["id"]}
                                for s in strat["strategies"][1:4]],
               "chip_notes": [{"label": c["label"], "verdict": c["verdict"], "best_gw": c["best_gw"]}
                              for c in strat["chips"] if c["available"]]}

        call = decide.transfer(strat, None, strategy.HIT_MARGIN)            # the card on Transfers, in the same words
        cap_xp = scores[armband].by_gw.get(nxt, 0) if armband else 0
        try:                                                  # the Planner's answer about chips, so the pages agree
            chip_call = decide.chip(decide.chip_plan(conn_data, client, team_id, nxt))
        except Exception:
            log.exception("chip plan unavailable")
            chip_call = None
        steps = build_steps(strat, alerts, caps, armband and players[armband]["web_name"], cap_xp, pflags,
                            squad.pending_transfers, squad.free_transfers, nxt, picked=bool(picked), chip_plan=chip_call,
                            moves=[(players[t["out"]]["web_name"], players[t["in"]]["web_name"]) for t in moves], chip=chip)
    # act now or wait: for the moves in your plan, or else for the ones the app would make
    want = moves or [{"out": m["out"], "in": m["in"]} for s in steps["steps"] if s["id"] == "transfers" for m in s.get("moves") or []]
    sells = {k.element: k.sell_price for k in squad.picks}
    try:
        games = client.fixtures()                  # which matches are over changes by the hour; the saved copy is from this morning
    except Exception:
        games = fixtures
    spare = squad.bank + sum(sells.get(m["out"], 0) - players[m["in"]]["now_cost"] for m in want)
    fielded = {k.element for k in side.picks} - {m["out"] for m in want} | {m["in"] for m in want}
    deadlines = [{"gw": e["id"], "deadline": e["deadline_time"]} for e in boot["events"]
                 if e["id"] >= nxt][:4]
    return {"manager": squad.manager, "team_id": team_id, "current_gw": cur, "next_gw": nxt,
            "deadline": events[nxt]["deadline_time"], "deadlines": deadlines,
            "free_transfers": squad.free_transfers, "bank": squad.bank / 10, "pending_transfers": squad.pending_transfers,
            "bank_source": squad.bank_source, "ft_source": squad.ft_source,
            "chips_available": strat["chips_available"], "last": last, "alerts": alerts, "price_flags": pflags,
            "captains": caps, "blanks": blanks, "doubles": doubles, "recommendation": rec,
            "fixtures": [{"id": k.element, "name": players[k.element]["web_name"], "pos": POS[players[k.element]["element_type"]],
                          "starter": k.position <= 11, "fixtures": fx(k.element)} for k in squad.picks],
            "chips_used": [{"chip": c["name"], "gw": c["event"]} for c in squad.chips_used],
            "value": hrows[cur]["value"] / 10 if cur in hrows else None,
            "lineup": [{"id": k.element, "slot": k.position, "pos": POS[players[k.element]["element_type"]],
                        "name": players[k.element]["web_name"], "captain": k.is_captain, "vice": k.is_vice,
                        "xp": round(scores[k.element].by_gw.get(nxt, 0), 1), "fixtures": fx(k.element),
                        "flag": next((a["severe"] and "red" or "amber" for a in alerts if a["id"] == k.element), None)}
                       for k in squad.picks],
            "workflow": wf, "steps": steps["steps"], "headline": steps["headline"], "todo": steps["todo"], "live": live,
            "transfer": call and {k: call[k] for k in ("title", "sure", "verdict", "lines")},
            "when": timing.when(boot, games, [] if chip == "freehit" else want, fielded, spare, nxt), 
            "watch": _watch(client, players, games, sorted(fielded) if chip == "bboost" else [p["id"] for p in xi], alerts, cur),
            "ready_gw": ready_gw, "last_ingest": last_ingest, "checks": myteam.checks(saved, nxt)}


CHIP_NAMES = {"wildcard": "Wildcard", "freehit": "Free Hit", "bboost": "Bench Boost", "3xc": "Triple Captain"}


def planned(plan: dict | None, gw: int, squad, players: dict) -> tuple[list[dict], str | None]:
    """(moves, chip) saved in your plan for `gw`; moves that no longer fit your squad (sold already, unknown) are left out."""
    have, moves = {k.element for k in squad.picks}, []
    for t in (plan or {}).get("transfers") or []:
        try:
            g, o, i = int(t["gw"]), int(t["out"]), int(t["in"])
        except (KeyError, TypeError, ValueError):
            continue
        if g == gw and o in have and i in players and i not in have:
            have = have - {o} | {i}
            moves.append({"out": o, "in": i})
    chip = next((c.get("chip") for c in (plan or {}).get("chips") or [] if isinstance(c, dict) and str(c.get("gw")) == str(gw)), None)
    return moves, chip if chip in CHIP_NAMES else None


def _watch(client, players: dict, fixtures: list[dict], ids: list[int], alerts: list[dict], cur: int) -> dict:
    """What an injury flag does not say about the players whose points count (your eleven, or all fifteen with Bench Boost):
    who barely played last week, and who is one booking from a ban."""
    flagged = {a["id"] for a in alerts}
    short = []
    try:
        mine = {players[i]["team"] for i in ids}
        todo = {t for f in fixtures if f.get("event") == cur and not (f.get("finished") or f.get("finished_provisional")) for t in (f["team_h"], f["team_a"])}
        played = {t for f in fixtures if f.get("event") == cur for t in (f["team_h"], f["team_a"])} - todo
        if cur >= 1 and mine & played:
            mins = {e["id"]: (e.get("stats") or {}).get("minutes", 0) for e in client.live(cur)["elements"]}
            short = [{"id": i, "name": players[i]["web_name"], "minutes": mins[i]} for i in ids
                     if i in mins and i not in flagged and players[i]["team"] in played and mins[i] < 46]
    except Exception:                          # a bonus: never break Home over it
        log.info("last week's minutes unavailable", exc_info=True)
    n = ycards.played(fixtures)
    return {"short": short, "gw": cur, "ban": [{"id": i, "name": players[i]["web_name"]} for i in ids if ycards.of(players[i], n)["yc_to_ban"] == 1]}


def _side(squad, moves: list[dict], chip: str | None, players: dict, scores: dict, gw: int):
    """The fifteen you will field: today's squad, or the planned one in its best order (so checks look at the right players)."""
    if not moves:
        return squad
    ids = {k.element for k in squad.picks}
    for t in moves:
        ids = ids - {t["out"]} | {t["in"]}
    if not ids <= set(scores):
        return squad
    best = valuation.lineup(players, scores, ids, gw, chip)
    order = [p["id"] for p in best["xi"] + best["bench"]]
    old = next((k.element for k in squad.picks if k.is_captain), None)
    cap = old if old in ids else best["captain"]
    return SimpleNamespace(picks=[SimpleNamespace(element=i, position=n, is_captain=i == cap) for n, i in enumerate(order, 1)])


def _names(items, n=3):
    names = [i["name"] for i in items]
    return ", ".join(names[:n]) + (f" +{len(names) - n} more" if len(names) > n else "")


def build_steps(strat, alerts, caps, cap_name, cap_xp, pflags, pending, free_transfers, gw, picked: bool = False,
                chip_plan: dict | None = None, moves: list | None = None, chip: str | None = None) -> dict:
    """The app's advice for the gameweek: each step has a status (todo / watch / ok) and one plain sentence.
    covered: already on the deadline checklist, which Home shows above these."""
    steps = []
    # 1. squad health
    starters = [a for a in alerts if a["starter"] and a["severe"]]
    doubts = [a for a in alerts if not (a["starter"] and a["severe"])]
    if starters:
        steps.append({"id": "health", "status": "todo", "title": f"{len(starters)} starter{'s' if len(starters) > 1 else ''} unavailable",
                      "detail": _names(starters) + " won't play. Replace them or check the bench covers.",
                      "cta": {"label": "See news", "href": "/players#injuries"},
                      "players": [a["id"] for a in starters]})
    elif doubts:
        steps.append({"id": "health", "status": "watch", "title": f"{len(doubts)} fitness doubt{'s' if len(doubts) > 1 else ''}",
                      "detail": _names(doubts) + ". Check again closer to the deadline.", "cta": {"label": "See news", "href": "/players#injuries"},
                      "players": [a["id"] for a in doubts]})
    else:
        steps.append({"id": "health", "status": "ok", "title": "Squad is fit", "detail": "No injury or suspension flags.", "cta": None})
    # 2. transfers
    strategies = strat["strategies"]
    call = decide.advice(strat)
    move, base = call["pick"], call["stay"] or {}
    ranked_top = strategies[0]
    remake = chip or (chip_plan["chip"] if chip_plan and chip_plan["now"] else None)
    if moves and call["better"] and chip not in ("freehit", "wildcard"):          # clearly worth changing: say so, here as on Transfers
        steps.append({"id": "transfers", "status": "watch", "title": "There is a better option than your planned transfers",
                      "detail": f"{decide._moves(move) if move['moves'] else 'Making no transfer'} projects {call['gap']:.1f} points more over the next five weeks.",
                      "cta": {"label": "Compare", "href": "/transfers"}})
    elif moves or chip in ("freehit", "wildcard"):               # already decided: never advise something else on top of it
        n = len(moves or [])
        steps.append({"id": "transfers", "status": "ok" if n else "todo",
                      "title": (f"{n} transfer{'s' if n != 1 else ''} planned" if n else f"Choose your {CHIP_NAMES[chip]} team"),
                      "detail": ((", ".join(f"{o} to {i}" for o, i in moves) + ". " if n and n <= 3 else "") +
                                 "Confirm them on FPL before the deadline." if n else "The chip is in your plan but no players are chosen yet."),
                      "cta": {"label": "See them" if n else "Choose players", "href": "/transfers"}, "covered": bool(n)})
    elif remake in ("freehit", "wildcard"):
        steps.append({"id": "transfers", "status": "ok", "title": "No normal transfer this week",
                      "detail": f"The {CHIP_NAMES[remake]} below picks a new team without using your free transfers.", "cta": None})
    elif move["moves"]:                                      # the best move beats making none
        n = len(move["moves"])
        pend = f" ({pending} already made on FPL)" if pending else ""
        steps.append({"id": "transfers", "status": "todo", "title": f"Make {n} transfer{'s' if n > 1 else ''}{pend}",
                      "detail": "",
                      "stats": {"gain": round(move["gain"] - base.get("gain", 0.0), 2), "hit": move["hit"], "net": round(move["net"] - base.get("net", 0.0), 2),
                                "places": move["rank_gain"] - (base.get("rank_gain") or 0) if move.get("rank_gain") is not None else None},
                      "cta": {"label": "Plan it", "href": "/transfers#tab=suggest"}, "apply": move["apply"],
                      "moves": [{"out": m["out"], "in": m["in"], "out_name": m["out_name"], "in_name": m["in_name"], "price": m["price"]}
                                for m in move["moves"]]})
        steps[-1]["apply"] = {**move["apply"], "chips": []}          # the chip is its own step
    else:
        thin = max((x for x in strategies if x.get("thin") and x["net"] > 0), key=lambda x: x["net"], default=None)
        why = (f"The best hit ({thin['why']}) comes out only {thin['net']:.1f} pts ahead after the −{thin['hit']}: too close to be worth it. "
               if thin else "")
        steps.append({"id": "transfers", "status": "ok", "title": "Roll your transfer" if free_transfers else "No more transfers",
                      "detail": why + (f"No move is worth it this week. You keep {free_transfers} free transfer{'s' if free_transfers != 1 else ''}."
                                       if free_transfers else "Your next free transfer comes after this deadline." if why
                                       else "No points hit is worth taking. Your next free transfer comes after this deadline."),
                      "cta": {"label": "Browse options", "href": "/transfers#tab=suggest"}})
    # 3. captain
    best = caps[0] if caps else None
    if best and cap_name and not best["current"] and best["xp"] - cap_xp >= 0.3:
        steps.append({"id": "captain", "status": "todo", "title": f"Captain {best['name']}",
                      "detail": f"{cap_name} is your captain on Pick Team. {best['name']} projects about {best['xp'] - cap_xp:.1f} higher.",
                      "cta": {"label": "Pick team", "href": "/pick"},
                      "players": [best["id"]]})
    else:
        steps.append({"id": "captain", "status": "ok", "title": f"Captain {cap_name or '—'} is fine",
                      "detail": "One of your top options." if cap_name else "No captain found.", "cta": None, "covered": bool(cap_name),
                      "players": [c["id"] for c in caps if c["current"]]})
    # 4. chip: the chip plan (Planner) decides when; without it, the strategy search's own view
    chip_now = ranked_top if ranked_top["kind"] == "chip" else None
    if chip:
        steps.append({"id": "chip", "status": "todo", "title": f"Switch on your {CHIP_NAMES[chip]} on FPL",
                      "detail": f"It is in your plan for GW{gw}. FPL only counts it if you activate it there before the deadline.",
                      "cta": {"label": "See the team", "href": "/pick"}, "covered": True})
    elif chip_plan:
        use = next((x for x in strategies if x.get("chip") == chip_plan["chip"] and x["kind"] == "chip"), None)
        steps.append({"id": "chip", "status": "todo" if chip_plan["now"] else "ok", "title": chip_plan["title"],
                      "detail": chip_plan["lines"][0], "cta": {"label": "Chip timing", "href": "/strategy"},
                      "apply": use["apply"] if use and chip_plan["now"] else None})
    elif chip_now:
        steps.append({"id": "chip", "status": "todo", "title": f"Play {chip_now['label'].replace(' now', '')}",
                      "detail": chip_now["why"], "cta": {"label": "See why", "href": "/transfers#tab=suggest"}, "apply": chip_now["apply"]})
    else:
        waits = [c for c in strat["chips"] if c["available"] and str(c["verdict"]).startswith("Wait")]
        w = min(waits, key=lambda c: c["best_gw"]) if waits else None
        steps.append({"id": "chip", "status": "ok", "title": "No chip this week",
                      "detail": f"Best timing: {w['label']} in GW{w['best_gw']}." if w else "Nothing is worth playing now.",
                      "cta": {"label": "Chip timing", "href": "/strategy"} if w else None})
    # 5. prices
    falls = [f for f in pflags if f["dir"] == "fall"]
    rises = [f for f in pflags if f["dir"] == "rise"]
    if falls:
        steps.append({"id": "prices", "status": "watch", "title": f"{_names(falls)} may fall in price",
                      "detail": "Selling before the drop keeps value. " + (f"{_names(rises)} may rise." if rises else ""),
                      "cta": {"label": "Prices", "href": "/players#prices"},
                      "players": [f["id"] for f in falls + rises]})
    elif rises:
        steps.append({"id": "prices", "status": "ok", "title": f"{_names(rises)} about to rise",
                      "detail": "Nothing to do; your team value goes up.", "cta": {"label": "Prices", "href": "/players#prices"},
                      "players": [f["id"] for f in rises]})
    else:
        steps.append({"id": "prices", "status": "ok", "title": "No price moves expected", "detail": "", "cta": None})
    todo = sum(1 for x in steps if x["status"] == "todo")
    headline = (f"{todo} thing{'s' if todo != 1 else ''} to do before the GW{gw} deadline" if todo else f"You're set for GW{gw}")
    return {"steps": steps, "todo": todo, "headline": headline}

"""Home dashboard: 'what do I do this gameweek?' in one payload."""
from __future__ import annotations

import time

from . import chips as chipmod, live as livemod, recommend, strategy, workflow
from .pitch import POS, _pflag, team_fixtures
from .squad import gw_context, load_squad

_CACHE: dict = {}      # strategy search is the slow part (~4 s); reuse it for a few minutes
CACHE_TTL = 1800

STATUS = {"a": "Available", "d": "Doubtful", "i": "Injured", "s": "Suspended", "u": "Unavailable", "n": "Not in squad"}


def status(conn_data_boot: dict, conn=None) -> dict:
    """Light payload for the top bar: next deadline and data freshness (no team needed)."""
    boot = conn_data_boot
    cur, nxt = gw_context(boot["events"])
    ev = {e["id"]: e for e in boot["events"]}
    return {"current_gw": cur, "next_gw": nxt, "deadline": ev[nxt]["deadline_time"] if nxt in ev else None}


def build(conn_data, client, team_id: int, last_ingest=None, light: bool = False) -> dict:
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

    last = None
    if cur in hrows:
        r = hrows[cur]
        last = {"gw": cur, "points": r["points"], "net": r["points"] - r["event_transfers_cost"],
                "rank": r.get("rank"), "overall_rank": r.get("overall_rank"), "total": r.get("total_points"),
                "average": events[cur].get("average_entry_score"), "finished": bool(events[cur]["finished"])}

    alerts, pflags = [], []
    for pk in squad.picks:
        p = players[pk.element]
        st = p.get("status", "a")
        chance = p.get("chance_of_playing_next_round")
        if st != "a" or p.get("news") or (chance is not None and chance < 100):
            alerts.append({"id": p["id"], "name": p["web_name"], "team": teams[p["team"]]["short_name"],
                           "status": st, "status_label": STATUS.get(st, st), "chance": chance,
                           "news": p.get("news") or "", "starter": pk.position <= 11,
                           "severe": st in ("i", "s", "u") or (chance is not None and chance <= 25)})
        f = _pflag(p)
        if f["dir"]:
            pflags.append({"id": p["id"], "name": p["web_name"], "team": teams[p["team"]]["short_name"],
                           "dir": f["dir"], "eta": f["eta"]})
    alerts.sort(key=lambda a: (not a["severe"], not a["starter"]))

    caps = []
    for pid, xp in recommend.captain_options(squad, scores, nxt, 3):
        p = players[pid]
        caps.append({"id": pid, "name": p["web_name"], "team": teams[p["team"]]["short_name"], "xp": round(xp, 1),
                     "fixtures": fx(pid), "current": any(k.element == pid and k.is_captain for k in squad.picks)})

    blanks = [players[k.element]["web_name"] for k in squad.picks[:11] if not tf.get(players[k.element]["team"])]
    doubles = [players[k.element]["web_name"] for k in squad.picks if len(tf.get(players[k.element]["team"], [])) > 1]

    if light:       # current state only: no strategy search, so Home loads instantly
        used = [{"name": c["name"], "event": c["event"]} for c in squad.chips_used]
        strat = {"chips_available": chipmod.available_chips(used, nxt)}
        rec = wf = steps = None
        steps = {"steps": [], "todo": 0, "headline": ""}
    else:
        key = (team_id, nxt, squad.free_transfers, squad.bank, tuple(k.element for k in squad.picks))
        hit = _CACHE.get(key)
        if hit and (recommend.PROJ["hold"] or time.time() - hit[0] < CACHE_TTL):
            strat, wf = hit[1], hit[2]
        else:
            strat = strategy.build(conn_data, client, team_id, nxt, None, None, 5)
            wf = workflow.build(boot, scores, squad, strat, nxt)
            _CACHE.clear()
            _CACHE[key] = (time.time(), strat, wf)
        top = strat["strategies"][0]
        rec = {"label": top["label"], "why": top["why"], "score": top["score"], "kind": top["kind"], "chip": top.get("chip"),
               "moves": top["moves"], "hit": top["hit"], "apply": top["apply"], "id": top["id"],
               "alternatives": [{"label": s["label"], "score": s["score"], "why": s["why"], "id": s["id"]}
                                for s in strat["strategies"][1:4]],
               "chip_notes": [{"label": c["label"], "verdict": c["verdict"], "best_gw": c["best_gw"]}
                              for c in strat["chips"] if c["available"]]}

        cap_pick = next((k for k in squad.picks if k.is_captain), None)
        cap_xp = scores[cap_pick.element].by_gw.get(nxt, 0) if cap_pick else 0
        steps = build_steps(strat, alerts, caps, cap_pick and players[cap_pick.element]["web_name"], cap_xp, pflags,
                            squad.pending_transfers, squad.free_transfers, nxt)
    live = None
    if cur >= 1 and not events[cur]["finished"]:
        try:
            live = livemod.build(conn_data, client, team_id, cur)
        except Exception:                      # live data is a bonus; never break the dashboard
            live = None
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
            "ready_gw": ready_gw, "last_ingest": last_ingest}


def _names(items, n=3):
    names = [i["name"] for i in items]
    return ", ".join(names[:n]) + (f" +{len(names) - n} more" if len(names) > n else "")


def build_steps(strat, alerts, caps, cap_name, cap_xp, pflags, pending, free_transfers, gw) -> dict:
    """The gameweek checklist: each step has a status (todo / watch / ok) and one plain sentence."""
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
    move = next((x for x in strategies if x["kind"] != "chip"), strategies[0])
    ranked_top = strategies[0]
    if move["kind"] == "transfers" and move["moves"]:         # best non-chip option beats rolling
        n = len(move["moves"])
        pend = f" ({pending} already made on FPL)" if pending else ""
        steps.append({"id": "transfers", "status": "todo", "title": f"Make {n} transfer{'s' if n > 1 else ''}{pend}",
                      "detail": "; ".join(f"{m['out_name']} → {m['in_name']}" for m in move["moves"][:3]) +
                                f" · about {move['gain']:+.1f} pts over the next few GWs" + (f", −{move['hit']} hit" if move["hit"] else ""),
                      "cta": {"label": "Plan it", "href": "/team#tab=suggest"}, "apply": move["apply"],
                      "moves": [{"out": m["out"], "in": m["in"], "out_name": m["out_name"], "in_name": m["in_name"], "price": m["price"]}
                                for m in move["moves"]]})
    else:
        steps.append({"id": "transfers", "status": "ok", "title": "Roll your transfer",
                      "detail": f"No move is worth it this week. You keep {free_transfers} free transfer{'s' if free_transfers != 1 else ''}.",
                      "cta": {"label": "Browse options", "href": "/team#tab=suggest"}})
    # 3. captain
    best = caps[0] if caps else None
    if best and cap_name and not best["current"] and best["xp"] - cap_xp >= 0.3:
        steps.append({"id": "captain", "status": "todo", "title": f"Captain {best['name']}",
                      "detail": f"{cap_name} is set now; {best['name']} projects about {best['xp'] - cap_xp:.1f} higher.", "cta": None,
                      "players": [best["id"]]})
    else:
        steps.append({"id": "captain", "status": "ok", "title": f"Captain {cap_name or '—'} is fine",
                      "detail": "Your armband is on one of your top options.", "cta": None,
                      "players": [c["id"] for c in caps if c["current"]]})
    # 4. chip
    chip_now = ranked_top if ranked_top["kind"] == "chip" else None
    waits = [c for c in strat["chips"] if c["available"] and str(c["verdict"]).startswith("Wait")]
    if chip_now:
        steps.append({"id": "chip", "status": "todo", "title": f"Play {chip_now['label'].replace(' now', '')}",
                      "detail": chip_now["why"], "cta": {"label": "See why", "href": "/team#tab=suggest"}, "apply": chip_now["apply"]})
    elif waits:
        w = min(waits, key=lambda c: c["best_gw"])
        steps.append({"id": "chip", "status": "ok", "title": "No chip this week",
                      "detail": f"Best timing: {w['label']} in GW{w['best_gw']}.", "cta": {"label": "Chip timing", "href": "/strategy"}})
    else:
        steps.append({"id": "chip", "status": "ok", "title": "No chip this week", "detail": "Nothing is worth playing now.", "cta": None})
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

"""Home dashboard: 'what do I do this gameweek?' in one payload."""
from __future__ import annotations

import time

from . import recommend, strategy
from .pitch import POS, _pflag, team_fixtures
from .squad import gw_context, load_squad

_CACHE: dict = {}      # strategy search is the slow part (~4 s); reuse it for a few minutes
CACHE_TTL = 600

STATUS = {"a": "Available", "d": "Doubtful", "i": "Injured", "s": "Suspended", "u": "Unavailable", "n": "Not in squad"}


def status(conn_data_boot: dict, conn=None) -> dict:
    """Light payload for the top bar: next deadline and data freshness (no team needed)."""
    boot = conn_data_boot
    cur, nxt = gw_context(boot["events"])
    ev = {e["id"]: e for e in boot["events"]}
    return {"current_gw": cur, "next_gw": nxt, "deadline": ev[nxt]["deadline_time"] if nxt in ev else None}


def build(conn_data, client, team_id: int, last_ingest=None) -> dict:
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

    key = (team_id, nxt, ready_gw, squad.free_transfers, squad.bank, tuple(k.element for k in squad.picks),
           str(last_ingest))
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        strat = hit[1]
    else:
        strat = strategy.build(conn_data, client, team_id, nxt, None, None, 5)
        _CACHE.clear()
        _CACHE[key] = (time.time(), strat)
    top = strat["strategies"][0]
    rec = {"label": top["label"], "why": top["why"], "score": top["score"], "kind": top["kind"], "chip": top.get("chip"),
           "moves": top["moves"], "hit": top["hit"], "apply": top["apply"], "id": top["id"],
           "alternatives": [{"label": s["label"], "score": s["score"], "why": s["why"], "id": s["id"]}
                            for s in strat["strategies"][1:4]],
           "chip_notes": [{"label": c["label"], "verdict": c["verdict"], "best_gw": c["best_gw"]}
                          for c in strat["chips"] if c["available"]]}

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
            "ready_gw": ready_gw, "last_ingest": last_ingest}

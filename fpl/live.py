"""Daily live view: your squad's points so far this gameweek, fixtures by day, provisional bonus, projected auto-subs."""
from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .pitch import POS
from .squad import gw_context

LONDON = ZoneInfo("Europe/London")
POS_ORDER = list(POS.values())          # GK, DEF, MID, FWD
MIN_FORM = {"DEF": 3, "MID": 2, "FWD": 1}
STAT_KEYS = ("goals_scored", "assists", "clean_sheets", "bonus", "yellow_cards", "red_cards", "saves",
             "own_goals", "penalties_missed", "penalties_saved", "defensive_contribution")


def provisional_bonus(fixture: dict) -> dict[int, int]:
    """3/2/1 bonus from the fixture's BPS table, with FPL's tie rules."""
    bps = next((s for s in fixture.get("stats", []) if s.get("identifier") == "bps"), None)
    if not bps:
        return {}
    rows = sorted([(x["value"], x["element"]) for x in bps.get("a", []) + bps.get("h", [])], reverse=True)
    out, rank, i = {}, 0, 0
    pts = [3, 2, 1]
    while i < len(rows) and rank < 3:
        j = i
        while j < len(rows) and rows[j][0] == rows[i][0]:
            j += 1
        for k in range(i, j):
            out[rows[k][1]] = pts[rank]
        rank += j - i
        i = j
    return out


def _started(f, now):
    if f.get("started") is not None:
        return bool(f["started"])
    return bool(f.get("kickoff_time")) and datetime.fromisoformat(f["kickoff_time"].replace("Z", "+00:00")) <= now


def _done(f):
    return bool(f.get("finished") or f.get("finished_provisional"))


def build(conn_data, client, team_id: int, gw: int | None = None, now: datetime | None = None) -> dict:
    boot, _ingested_fx, _summ, _ready = conn_data
    now = now or datetime.now(timezone.utc)
    cur, nxt = gw_context(boot["events"])
    gw = gw or cur
    ev = {e["id"]: e for e in boot["events"]}
    if gw not in ev or gw < 1 or gw > 38:
        raise ValueError("gw must be 1-38")
    if gw > cur:
        raise ValueError(f"GW{gw} has not started - live view covers GW{cur} or earlier")
    players = {e["id"]: e for e in boot["elements"]}
    teams = {t["id"]: t["short_name"] for t in boot["teams"]}
    fixtures = [f for f in client.fixtures(ttl=120) if f.get("event") == gw]
    live = {e["id"]: e for e in client.live(gw)["elements"]}
    picks_resp = client.picks(team_id, gw, ttl=120)
    picks = picks_resp["picks"]
    chip = picks_resp.get("active_chip")

    fx_by_id = {f["id"]: f for f in fixtures}
    bonus_of = {f["id"]: provisional_bonus(f) for f in fixtures}
    team_fx: dict[int, list[dict]] = {}
    for f in fixtures:
        team_fx.setdefault(f["team_h"], []).append(f)
        team_fx.setdefault(f["team_a"], []).append(f)

    def player_state(pid):
        p = players[pid]
        lv = live.get(pid, {"stats": {}, "explain": []})
        st = lv.get("stats", {})
        pts = st.get("total_points", 0)
        prov = 0
        for ex in lv.get("explain", []):
            f = fx_by_id.get(ex["fixture"])
            if not f or _done(f) and f.get("finished"):
                continue                       # official bonus already in total_points once finished
            added = sum(x["points"] for x in ex["stats"] if x["identifier"] == "bonus")
            if added == 0 and _started(f, now):
                prov += bonus_of.get(ex["fixture"], {}).get(pid, 0)
        fl = team_fx.get(p["team"], [])
        minutes = st.get("minutes", 0)
        appeared = minutes > 0 or bool(st.get("yellow_cards") or st.get("red_cards"))   # official: a card counts as playing
        if not fl:
            state = "blank"
        elif all(_done(f) for f in fl):
            state = "done" if appeared else "dnp"
        elif any(_started(f, now) and not _done(f) for f in fl):
            state = "playing" if appeared else "pending"
        elif any(_started(f, now) for f in fl):
            state = "playing" if appeared else "pending"
        else:
            state = "pending"
        return {"id": pid, "name": p["web_name"], "team": teams[p["team"]], "pos": POS[p["element_type"]],
                "minutes": minutes, "appeared": appeared, "pts": pts + prov, "bonus_prov": prov, "state": state,
                "stats": {k: st[k] for k in STAT_KEYS if st.get(k)},
                "fixtures": [{"opp": teams[f["team_a"] if f["team_h"] == p["team"] else f["team_h"]],
                              "home": f["team_h"] == p["team"], "kickoff": f.get("kickoff_time"),
                              "done": _done(f), "started": _started(f, now)} for f in fl]}

    rows = []
    for pk in sorted(picks, key=lambda x: x["position"]):
        r = player_state(pk["element"])
        r.update(slot=pk["position"], captain=pk["is_captain"], vice=pk["is_vice_captain"], mult=pk["multiplier"],
                 starter=pk["position"] <= 11, sub=None)
        rows.append(r)
    xi = [r for r in rows if r["starter"]]
    bench = [r for r in rows if not r["starter"]]

    out_states = ("dnp", "blank")
    if chip != "bboost":
        counts = {k: sum(1 for r in xi if r["pos"] == k) for k in POS_ORDER}
        for b in bench:
            if not b["appeared"]:
                continue
            for s in xi:
                if s["state"] not in out_states or s["sub"]:
                    continue
                if (s["pos"] == "GK") != (b["pos"] == "GK"):
                    continue
                if s["pos"] != b["pos"]:
                    c = dict(counts); c[s["pos"]] -= 1; c[b["pos"]] += 1
                    if any(c[k] < n for k, n in MIN_FORM.items()):
                        continue
                    counts = c
                s["sub"], b["sub"] = "out", "in"
                break
    cap = next((r for r in xi if r["captain"]), None)
    vice = next((r for r in xi + bench if r["vice"]), None)
    if cap and cap["state"] in out_states and vice and vice["state"] not in out_states:
        vice["mult"], cap["mult"] = cap["mult"] or 2, 0
        vice["captain_cover"] = True

    def counted(r):
        if r["starter"]:
            return r["sub"] != "out"
        return r["sub"] == "in" or chip == "bboost"

    total = 0
    for r in rows:
        r["counts"] = counted(r)
        r["total"] = r["pts"] * max(r["mult"], 1) if r["counts"] else 0
        if not r["starter"] and r["counts"]:
            r["total"] = r["pts"]
        total += r["total"]
    hit = (picks_resp.get("entry_history") or {}).get("event_transfers_cost", 0)

    days: dict[str, list] = {}
    mine_by_team: dict[str, list] = {}
    for r in rows:
        mine_by_team.setdefault(r["team"], []).append(r)
    for f in sorted(fixtures, key=lambda x: x.get("kickoff_time") or ""):
        k = f.get("kickoff_time")
        day = datetime.fromisoformat(k.replace("Z", "+00:00")).astimezone(LONDON) if k else None
        started, done = _started(f, now), _done(f)
        h, a = teams[f["team_h"]], teams[f["team_a"]]
        days.setdefault(day.strftime("%a %d %b") if day else "TBC", []).append({
            "id": f["id"], "home": h, "away": a, "time": day.strftime("%H:%M") if day else "",
            "score": f"{f['team_h_score']}-{f['team_a_score']}" if started and f.get("team_h_score") is not None else None,
            "state": "done" if done else "live" if started else "upcoming",
            "mine": [{"name": r["name"], "pts": r["pts"], "total": r["total"], "starter": r["starter"],
                      "captain": r["captain"], "state": r["state"]} for r in mine_by_team.get(h, []) + mine_by_team.get(a, [])]})
    playing_left = sum(1 for r in rows if r["counts"] and r["state"] in ("pending", "playing"))
    in_play = sum(1 for r in rows if r["counts"] and r["state"] == "playing")
    return {"gw": gw, "current_gw": cur, "chip": chip, "as_of": now.isoformat(timespec="seconds"),
            "finished": bool(ev[gw]["finished"]), "average": ev[gw].get("average_entry_score") or None,
            "total": total - hit, "gross": total, "hit": hit,
            "bonus_pending": any(r["bonus_prov"] for r in rows),
            "to_play": playing_left, "in_play": in_play, "yet_to_play": playing_left - in_play, "xi": xi, "bench": bench,
            "days": [{"day": d, "fixtures": fs} for d, fs in days.items()]}

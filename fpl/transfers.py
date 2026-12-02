"""Transfer history: every transfer from GW1 to now, grouped by gameweek, with the points the move has earned since."""
from __future__ import annotations

from .squad import gw_context

POS = ["", "GK", "DEF", "MID", "FWD"]


def _pts_since(summaries: dict, pid: int, gw: int) -> int:
    s = summaries.get(str(pid)) or summaries.get(pid) or {}
    return sum(h.get("total_points", 0) for h in s.get("history", []) if h["round"] >= gw)


def build(conn_data, client, team_id: int) -> dict:
    boot, _fixtures, summaries, _ready = conn_data
    cur, _ = gw_context(boot["events"])
    players = {e["id"]: e for e in boot["elements"]}
    teams = {t["id"]: t["short_name"] for t in boot["teams"]}
    hist = client.history(team_id)
    rows = {r["event"]: r for r in hist.get("current", [])}
    chips = {c["event"]: c["name"] for c in hist.get("chips", [])}

    def pl(pid, cost):
        e = players.get(pid, {})
        return {"id": pid, "name": e.get("web_name", f"#{pid}"), "team": teams.get(e.get("team"), ""),
                "pos": POS[e.get("element_type", 0)], "price": cost / 10, "now": e.get("now_cost", cost) / 10}

    by_gw: dict[int, list] = {}
    for t in sorted(client.transfers(team_id), key=lambda t: t["time"]):
        gw = t["event"]
        out, inn = pl(t["element_out"], t["element_out_cost"]), pl(t["element_in"], t["element_in_cost"])
        gain = _pts_since(summaries, t["element_in"], gw) - _pts_since(summaries, t["element_out"], gw)
        by_gw.setdefault(gw, []).append({"out": out, "in": inn, "time": t["time"], "gain": gain})
    groups = []
    for gw in sorted(by_gw, reverse=True):
        mv = by_gw[gw]
        groups.append({"gw": gw, "chip": chips.get(gw), "hit": rows.get(gw, {}).get("event_transfers_cost", 0),
                       "moves": mv, "gain": sum(m["gain"] for m in mv)})
    start = None
    try:
        start = [{**pl(p["element"], players.get(p["element"], {}).get("now_cost", 0)), "slot": p["position"]}
                 for p in client.picks(team_id, 1)["picks"]]
    except Exception:
        pass
    return {"current_gw": cur, "groups": groups, "start": start,
            "totals": {"transfers": sum(len(g["moves"]) for g in groups), "hits": sum(g["hit"] for g in groups),
                       "gain": sum(g["gain"] for g in groups)}}

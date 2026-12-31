"""Transfer history: every transfer from GW1 to now, grouped by gameweek, with the points the move has earned since."""
from __future__ import annotations

from .squad import gw_context

POS = ["", "GK", "DEF", "MID", "FWD"]


def _pts_since(summaries: dict, pid: int, gw: int, last: int = 38) -> int:
    s = summaries.get(str(pid)) or summaries.get(pid) or {}
    return sum(h.get("total_points", 0) for h in s.get("history", []) if gw <= h["round"] <= last)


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
        last = gw if chips.get(gw) == "freehit" else 38       # a Free Hit signing only counts in its own week
        gain = _pts_since(summaries, t["element_in"], gw, last) - _pts_since(summaries, t["element_out"], gw, last)
        by_gw.setdefault(gw, []).append({"out": out, "in": inn, "time": t["time"], "gain": gain})
    def net(moves: list[dict]) -> list[dict]:
        """What really changed by the deadline: A → B then B → C is A → C, and a player sold and bought back is no change."""
        outs, ins = {}, {}
        for m in moves:
            o, i = m["out"], m["in"]
            if o["id"] in ins:
                ins.pop(o["id"])
            else:
                outs[o["id"]] = o
            if i["id"] in outs:
                outs.pop(i["id"])
            else:
                ins[i["id"]] = i
        left, res = list(ins.values()), []
        for o in sorted(outs.values(), key=lambda x: (POS.index(x["pos"]), -x["price"])):
            i = max((x for x in left if x["pos"] == o["pos"]), key=lambda x: x["price"], default=None)
            if i is None:
                return moves
            left.remove(i)
            res.append({"out": o, "in": i, "time": moves[-1]["time"], "gain": pts(i["id"]) - pts(o["id"])})
        return res

    groups = []
    for gw in sorted(by_gw, reverse=True):
        last_ = gw if chips.get(gw) == "freehit" else 38
        pts = lambda pid: _pts_since(summaries, pid, gw, last_)
        made, mv = len(by_gw[gw]), net(by_gw[gw]) if chips.get(gw) in ("freehit", "wildcard") else by_gw[gw]
        groups.append({"gw": gw, "chip": chips.get(gw), "hit": rows.get(gw, {}).get("event_transfers_cost", 0),
                       "moves": mv, "made": made, "gain": sum(m["gain"] for m in mv)})
    start = None
    try:
        start = [{**pl(p["element"], players.get(p["element"], {}).get("now_cost", 0)), "slot": p["position"]}
                 for p in client.picks(team_id, 1)["picks"]]
    except Exception:
        pass
    return {"current_gw": cur, "groups": groups, "start": start,
            "totals": {"transfers": sum(len(g["moves"]) for g in groups), "hits": sum(g["hit"] for g in groups),
                       "gain": sum(g["gain"] for g in groups)}}

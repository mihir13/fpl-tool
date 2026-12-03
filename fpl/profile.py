"""Full single-player profile: FPL's own metrics, our projection, gameweek log, ranks among position, set pieces, cards."""
from __future__ import annotations

from . import cards, players
from .pitch import POS, _pflag

_RANKS = {"points": "total_points", "form": "form", "ppg": "points_per_game", "ict": "ict_index", "xgi": "expected_goal_involvements",
          "bonus": "bps", "value": "value_season", "selected": "selected_by_percent"}


class UnknownPlayer(Exception):
    pass


class _El(dict):
    """An element that reads missing numeric fields as 0 (older snapshots and test data lack some)."""
    def __missing__(self, k):
        return 0


def _f(e, k):
    try:
        return float(e.get(k) or 0)
    except (TypeError, ValueError):
        return 0.0


def _rank(elements, el, key):
    peers = sorted((_f(x, key) for x in elements if x["element_type"] == el["element_type"]), reverse=True)
    v = _f(el, key)
    return {"rank": peers.index(v) + 1, "of": len(peers)}


def build(conn_data, pid: int) -> dict:
    boot, fixtures, summaries, ready = conn_data
    el = next((e for e in boot["elements"] if e["id"] == pid), None)
    if not el:
        raise UnknownPlayer(pid)
    el = _El(el)
    teams = {t["id"]: t for t in boot["teams"]}
    tm = teams[el["team"]]
    scores, nxt = players.scores_for(conn_data)
    sc = scores.get(pid)
    hist = (summaries.get(pid) or summaries.get(str(pid)) or {}).get("history", [])
    by: dict[int, dict] = {}
    for h in map(_El, hist):   # double gameweeks arrive as two rows: sum them
        g = by.setdefault(h["round"], {"gw": h["round"], "opp": [], "pts": 0, "min": 0, "g": 0, "a": 0, "cs": 0, "gc": 0, "sv": 0, "bonus": 0, "bps": 0,
                                       "yc": 0, "rc": 0, "xg": 0.0, "xa": 0.0, "xgc": 0.0, "ict": 0.0, "dc": 0, "cost": 0, "sel": 0, "net": 0})
        sh, sa = h.get("team_h_score"), h.get("team_a_score")
        res = "" if sh is None else f' {sh}-{sa}'
        g["opp"].append(f'{teams.get(h["opponent_team"], {"short_name": "?"})["short_name"]} ({"H" if h["was_home"] else "A"}){res}')
        g["pts"] += h["total_points"]; g["min"] += h["minutes"]; g["g"] += h["goals_scored"]; g["a"] += h["assists"]
        g["cs"] += h["clean_sheets"]; g["gc"] += h["goals_conceded"]; g["sv"] += h["saves"]; g["bonus"] += h["bonus"]; g["bps"] += h["bps"]
        g["yc"] += h["yellow_cards"]; g["rc"] += h["red_cards"]; g["dc"] += h.get("defensive_contribution") or 0
        g["xg"] += float(h.get("expected_goals") or 0); g["xa"] += float(h.get("expected_assists") or 0); g["xgc"] += float(h.get("expected_goals_conceded") or 0)
        g["ict"] += float(h.get("ict_index") or 0); g["cost"] = h["value"] / 10; g["sel"] = h["selected"]; g["net"] += h["transfers_balance"]
    log = [by[k] for k in sorted(by)]
    for g in log:
        for k in ("xg", "xa", "xgc", "ict"):
            g[k] = round(g[k], 2)
    nxt_fx = []
    for f in sorted((f for f in fixtures if f.get("event") and not f.get("finished") and el["team"] in (f["team_h"], f["team_a"])),
                    key=lambda f: (f["event"], f.get("kickoff_time") or "")):
        home = f["team_h"] == el["team"]
        o = teams[f["team_a"] if home else f["team_h"]]
        nxt_fx.append({"gw": f["event"], "opp": o["short_name"], "home": home, "fdr": f["team_h_difficulty"] if home else f["team_a_difficulty"],
                       "kickoff": f.get("kickoff_time")})
    by_gw = {g: round(v, 2) for g, v in (sc.by_gw.items() if sc else [])}
    for f in nxt_fx:
        f["xp"] = by_gw.get(f["gw"]) if f["gw"] <= nxt + players.HORIZON - 1 else None
    nxt_fx = nxt_fx[:8]
    mins = el["minutes"] or 0
    n90 = mins / 90 if mins else 0
    starts, played = el.get("starts") or 0, sum(1 for g in log if g["min"] > 0)
    order = lambda k, label: ({"label": label, "n": el[k + "_order"], "text": el.get(k + "_text") or ""} if el.get(k + "_order") else None)
    setp = [x for x in (order("penalties", "Penalties"), order("corners_and_indirect_freekicks", "Corners & indirect FKs"),
                        order("direct_freekicks", "Direct free kicks")) if x]
    last5 = log[-5:]
    return {
        "id": pid, "name": el["web_name"], "full": f'{el.get("first_name", "")} {el.get("second_name", "")}'.strip() or el["web_name"], "team": tm["short_name"], "team_name": tm["name"],
        "pos": POS[el["element_type"]], "price": el["now_cost"] / 10, "status": el["status"], "chance": el.get("chance_of_playing_next_round"),
        "news": el.get("news") or "", "flag": _pflag(el)["dir"], "cards": cards.of(el, cards.played(fixtures)), "next_gw": nxt,
        "proj": {"xp1": round(sc.by_gw.get(nxt, 0), 2) if sc else None, "xp5": round(sc.total, 1) if sc else None,
                 "p_play": round(sc.p_play, 2) if sc else None, "by_gw": by_gw, "fpl_ep_next": _f(el, "ep_next"), "fpl_ep_this": _f(el, "ep_this")},
        "fixtures": nxt_fx,
        "season": {"points": el["total_points"], "ppg": _f(el, "points_per_game"), "form": _f(el, "form"), "minutes": mins, "starts": starts, "apps": played,
                   "goals": el["goals_scored"], "assists": el["assists"], "cs": el["clean_sheets"], "gc": el["goals_conceded"], "saves": el["saves"],
                   "bonus": el["bonus"], "bps": el["bps"], "yc": el["yellow_cards"], "rc": el["red_cards"], "og": el["own_goals"],
                   "pen_miss": el["penalties_missed"], "pen_save": el["penalties_saved"], "dream": el.get("dreamteam_count", 0),
                   "xg": _f(el, "expected_goals"), "xa": _f(el, "expected_assists"), "xgi": _f(el, "expected_goal_involvements"), "xgc": _f(el, "expected_goals_conceded"),
                   "xg90": _f(el, "expected_goals_per_90"), "xa90": _f(el, "expected_assists_per_90"), "xgi90": _f(el, "expected_goal_involvements_per_90"),
                   "xgc90": _f(el, "expected_goals_conceded_per_90"), "dc": el.get("defensive_contribution", 0), "dc90": _f(el, "defensive_contribution_per_90"),
                   "cbi": el.get("clearances_blocks_interceptions", 0), "tackles": el.get("tackles", 0), "recoveries": el.get("recoveries", 0),
                   "infl": _f(el, "influence"), "creat": _f(el, "creativity"), "threat": _f(el, "threat"), "ict": _f(el, "ict_index"),
                   "pts90": round(el["total_points"] / n90, 2) if n90 else 0, "mins_per_start": round(mins / starts) if starts else 0,
                   "value_season": _f(el, "value_season"), "value_form": _f(el, "value_form")},
        "ranks": {k: _rank(boot["elements"], el, v) for k, v in _RANKS.items()},
        "form5": {"pts": [g["pts"] for g in last5], "avg": round(sum(g["pts"] for g in last5) / len(last5), 1) if last5 else 0,
                  "mins": sum(g["min"] for g in last5)},
        "ownership": {"selected": _f(el, "selected_by_percent"), "in_event": el["transfers_in_event"], "out_event": el["transfers_out_event"],
                      "in_total": el["transfers_in"], "out_total": el["transfers_out"]},
        "price_info": {"now": el["now_cost"] / 10, "since_start": el["cost_change_start"] / 10, "this_gw": el["cost_change_event"] / 10,
                       "pct": _f(el, "price_change_percent")},
        "set_pieces": setp, "log": log,
    }

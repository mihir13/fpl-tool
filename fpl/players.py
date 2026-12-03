"""All-players table: projections, availability, price movement and next fixtures, with your squad flagged."""
from __future__ import annotations

from . import cards, recommend
from .pitch import POS, _pflag, team_fixtures
from .squad import gw_context, load_squad

HORIZON = 5
_CACHE: dict = {}


def scores_for(conn_data):
    """Projections for every player over the standard horizon (shared with the player profile page), cached per data version."""
    boot, fixtures, summaries, ready_gw = conn_data
    _cur, nxt = gw_context(boot["events"])
    key = (nxt, ready_gw, len(boot["elements"]), boot["elements"][0].get("now_cost"), sum(e["now_cost"] for e in boot["elements"]))
    if key not in _CACHE:
        _CACHE.clear()
        _CACHE[key] = recommend.score_players(boot, fixtures, summaries, ready_gw, nxt, HORIZON)
    return _CACHE[key], nxt


def build(conn_data, client, team_id: int | None) -> dict:
    boot, fixtures, summaries, ready_gw = conn_data
    scores, nxt = scores_for(conn_data)
    teams = {t["id"]: t["short_name"] for t in boot["teams"]}
    tmap = {t["id"]: t for t in boot["teams"]}
    mine = {p.element for p in load_squad(client, team_id, boot).picks} if team_id else set()
    fx = {g: team_fixtures(fixtures, tmap, g) for g in range(nxt, min(38, nxt + 2) + 1)}
    played = cards.played(fixtures)
    rows = []
    for e in boot["elements"]:
        sc = scores.get(e["id"])
        if sc is None:
            continue
        pf = _pflag(e)
        rows.append({
            "id": e["id"], "name": e["web_name"], "team": teams[e["team"]], "pos": POS[e["element_type"]],
            "price": e["now_cost"] / 10, "form": float(e.get("form") or 0), "ppg": float(e.get("points_per_game") or 0),
            "total_points": e.get("total_points", 0), "selected": float(e.get("selected_by_percent") or 0),
            "xp1": round(sc.by_gw.get(nxt, 0), 2), "xp5": round(sc.total, 1), "p_play": round(sc.p_play, 2),
            "status": e.get("status", "a"), "chance": e.get("chance_of_playing_next_round"),
            "news": e.get("news") or "", "flag": pf["dir"], **cards.of(e, played), "mine": e["id"] in mine,
            "fixtures": [[f["opp"], f["home"], f["fdr"]] for g in fx for f in fx[g].get(e["team"], [])]})
    return {"next_gw": nxt, "horizon": [nxt, min(38, nxt + HORIZON - 1)], "teams": sorted(teams.values()), "players": rows}

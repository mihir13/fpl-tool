"""Players and clubs: the full list, one player, two compared, prices, injuries and fixtures."""
from __future__ import annotations

from fastapi import HTTPException

from .. import config, model, news, outlook, players, prices, service, ticker
from ..client import FPLError
from ..squad import gw_context


def register(app, w) -> None:
    @app.get("/api/players")
    def api_players(team_id: str | None = None):
        return w.call(players.build, team_id)

    @app.get("/api/compare")
    def api_compare(a: int, b: int, team_id: str | None = None):
        return w.call(lambda cd, client, tid: outlook.compare(cd, client, a, b), team_id)

    @app.get("/api/news")
    def api_news(team_id: str | None = None):
        tid = team_id or config.TEAM_ID
        try:
            boot = service.load_ingested(w.conn)[0]
            ids = set()
            if tid:
                from ..squad import load_squad
                ids = {p.element for p in load_squad(w.client, w.tid(tid), boot).picks}
            return news.build(w.conn, boot, ids)
        except service.NoDataError as e:
            raise HTTPException(503, str(e))
        except FPLError as e:
            raise HTTPException(502, f"FPL API problem: {e}")

    @app.get("/api/ticker")
    def api_ticker(start: int | None = None, n: int = 8, team_id: str | None = None):
        tid = team_id or config.TEAM_ID
        try:
            return ticker.build(service.load_ingested(w.conn), w.client,
                                w.tid(tid), start, n)
        except service.NoDataError as e:
            raise HTTPException(503, str(e))
        except ValueError as e:
            raise HTTPException(400, str(e))
        except FPLError as e:
            raise HTTPException(502, f"FPL API problem: {e}")

    @app.get("/api/prices")
    def api_prices(team_id: str | None = None):
        tid = team_id or config.TEAM_ID
        try:
            return prices.build(service.load_ingested(w.conn), w.conn, w.client,
                                w.tid(tid))
        except service.NoDataError as e:
            raise HTTPException(503, str(e))
        except FPLError as e:
            raise HTTPException(502, f"FPL API problem: {e}")

    @app.get("/api/prices/history")
    def api_price_history(element: int):
        try:
            return prices.history(w.conn, service.load_ingested(w.conn)[0], element)
        except service.NoDataError as e:
            raise HTTPException(503, str(e))
        except ValueError as e:
            raise HTTPException(404, str(e))

    @app.get("/api/player/{pid}")
    def api_player(pid: int):
        """Everything the player card shows beyond the pitch data: last results, season totals, next fixtures."""
        try:
            boot, fixtures, summaries, ready = service.load_ingested(w.conn)
        except service.NoDataError as e:
            raise HTTPException(503, str(e))
        el = next((e for e in boot["elements"] if e["id"] == pid), None)
        if not el:
            raise HTTPException(404, "unknown player")
        teams = {t["id"]: t["short_name"] for t in boot["teams"]}
        hist = (summaries.get(pid) or summaries.get(str(pid)) or {}).get("history", [])
        by_gw: dict[int, dict] = {}
        for h in hist:     # a double gameweek has two rows: add them up
            g = by_gw.setdefault(h["round"], {"gw": h["round"], "opp": [], "pts": 0, "min": 0, "g": 0, "a": 0, "cs": 0, "bonus": 0})
            g["opp"].append(f'{teams.get(h["opponent_team"], "?")} ({"H" if h["was_home"] else "A"})')
            g["pts"] += h["total_points"]; g["min"] += h["minutes"]; g["g"] += h["goals_scored"]; g["a"] += h["assists"]
            g["cs"] += h["clean_sheets"]; g["bonus"] += h["bonus"]
        last = [by_gw[k] for k in sorted(by_gw)][-6:]
        nxt = [{"gw": f["event"], "opp": teams[f["team_a"] if f["team_h"] == el["team"] else f["team_h"]], "home": f["team_h"] == el["team"],
                "fdr": f["team_h_difficulty"] if f["team_h"] == el["team"] else f["team_a_difficulty"]}
               for f in sorted((f for f in fixtures if f.get("event") and not f.get("finished") and el["team"] in (f["team_h"], f["team_a"])),
                               key=lambda f: (f["event"], f.get("kickoff_time") or ""))[:6]]
        f_ = lambda k: float(el.get(k) or 0)
        from .. import cards
        return {"id": pid, "last": last, "next": nxt, "cards": cards.of(el, cards.played(fixtures)),
                "season": {"points": el["total_points"], "ppg": f_("points_per_game"), "minutes": el["minutes"], "starts": el.get("starts"),
                           "goals": el["goals_scored"], "assists": el["assists"], "clean_sheets": el["clean_sheets"], "bonus": el["bonus"],
                           "xg": f_("expected_goals"), "xa": f_("expected_assists"), "ict": f_("ict_index"), "saves": el.get("saves"),
                           "yellow": el["yellow_cards"], "red": el["red_cards"]},
                "price": {"now": el["now_cost"] / 10, "since_start": el["cost_change_start"] / 10, "this_gw": el["cost_change_event"] / 10,
                          "in": el["transfers_in_event"], "out": el["transfers_out_event"]}}

    @app.get("/api/profile/{pid}")
    def api_profile(pid: int):
        from .. import profile as profilemod
        try:
            return profilemod.build(service.load_ingested(w.conn), pid)
        except service.NoDataError as e:
            raise HTTPException(503, str(e))
        except profilemod.UnknownPlayer:
            raise HTTPException(404, "unknown player")

    @app.get("/api/explain/{pid}")
    def api_explain(pid: int, gw: int | None = None):
        try:
            boot, fixtures, summaries, ready = service.load_ingested(w.conn)
        except service.NoDataError as e:
            raise HTTPException(503, str(e))
        _cur, nxt = gw_context(boot["events"])
        gw = gw or nxt
        if pid not in {e["id"] for e in boot["elements"]} or not nxt <= gw <= 38:
            raise HTTPException(400, f"unknown player or gameweek (GW{nxt}-38)")
        return model.explain(boot, fixtures, summaries, nxt, pid, gw)

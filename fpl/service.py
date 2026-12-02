"""Glue: ingested data + live squad -> one analysis dict for the API and the page."""
from __future__ import annotations

from . import chips as chipmod, config, db, recommend
from .squad import load_squad


class NoDataError(RuntimeError):
    pass


def load_ingested(conn):
    boot = db.latest_snapshot(conn, "bootstrap")
    fixtures = db.latest_snapshot(conn, "fixtures")
    if not boot or not fixtures:
        raise NoDataError("No data yet - run `python -m fpl.ingest` first.")
    return boot, fixtures, db.all_latest(conn, "element_summary"), db.get_meta(conn, "ready_gw", 0)


def analyse(conn, client, team_id: int, bank_override=None, ft_override=None, horizon=None) -> dict:
    boot, fixtures, summaries, ready_gw = load_ingested(conn)
    squad = load_squad(client, team_id, boot, bank_override, ft_override)
    scores = recommend.score_players(boot, fixtures, summaries, ready_gw, squad.next_gw,
                                     horizon or config.HORIZON)
    by_id = {p["id"]: p for p in boot["elements"]}
    teams = {t["id"]: t["short_name"] for t in boot["teams"]}
    gws = sorted(next(iter(scores.values())).by_gw) if scores else []

    def row(pk):
        p, s = by_id[pk.element], scores[pk.element]
        return {"id": p["id"], "name": p["web_name"], "team": teams[p["team"]],
                "pos": ["", "GK", "DEF", "MID", "FWD"][p["element_type"]], "slot": pk.position,
                "price": p["now_cost"] / 10, "sell": pk.sell_price / 10,
                "captain": pk.is_captain, "vice": pk.is_vice, "score": s.total,
                "next": s.by_gw.get(squad.next_gw, 0), "p_play": s.p_play, "news": s.note}

    moves = recommend.suggest_transfers(boot, squad, scores)

    def name(i): return by_id[i]["web_name"]

    suggestions = [{"outs": [name(o) for o in m.outs], "ins": [name(i) for i in m.ins],
                    "gain": m.gain, "hit": m.hit, "net": m.net,
                    "spend": m.cost_delta / 10, "reason": m.reason} for m in moves]
    best_per_out: dict[int, float] = {}
    for m in recommend.single_swaps(boot, squad, scores):
        best_per_out.setdefault(m.outs[0], m.gain)
    singles_gain = list(best_per_out.values())
    return {
        "manager": squad.manager, "team_id": squad.team_id,
        "picks_gw": squad.picks_gw, "next_gw": squad.next_gw, "horizon_gws": gws,
        "ready_gw": ready_gw,
        "bank": squad.bank / 10, "bank_source": squad.bank_source,
        "free_transfers": squad.free_transfers, "ft_source": squad.ft_source,
        "pending_transfers": squad.pending_transfers,
        "squad": [row(p) for p in squad.picks],
        "suggestions": suggestions,
        "hold": not suggestions or suggestions[0]["net"] < 1.0,
        "captains": [{"name": name(i), "pts": round(v, 2)}
                     for i, v in recommend.captain_options(squad, scores, squad.next_gw)],
        "chips": chipmod.evaluate(squad, scores, singles_gain, fixtures),
    }

"""Advice: transfers, chips, captain, keep or sell, simulated futures, and how you compare with the field."""
from __future__ import annotations

import logging
import time

from fastapi import Body

from .. import decide, home, outlook, planner, rank, recommend, strategy, study, workflow, squad as squadmod
from ..squad import gw_context


def register(app, w) -> None:
    @app.get("/api/strategies")
    def api_strategies(gw: int | None = None, horizon: int = 5, team_id: str | None = None, risk: str = "balanced"):
        return w.call(strategy.build, team_id, gw, None, None, horizon, risk=risk)

    @app.post("/api/strategies")
    def api_strategies_plan(body: dict = Body(...), team_id: str | None = None):
        return w.call(strategy.build, team_id, body.get("gw"), body.get("transfers") or [],
                          body.get("chips") or [], int(body.get("horizon") or 5), risk=body.get("risk") or "balanced")

    @app.get("/api/chips")
    def api_chips(gw: int | None = None, horizon: int = 5, team_id: str | None = None):
        """When to play each chip you still hold: your gain, minus what the field gains from the chips it plays that week."""
        def go(conn_data, client, tid):
            plan = decide.chip_plan(conn_data, client, tid, gw, horizon)
            plan["decision"] = decide.chip(plan)
            return plan
        return w.call(go, team_id)

    @app.get("/api/montecarlo")
    def api_montecarlo(gw: int | None = None, horizon: int = 5, team_id: str | None = None, risk: str = "balanced", top: int = 6):
        k = (w.team(team_id), gw, horizon, risk, top, recommend.projections_at(), squadmod.stamp())
        hit = w.simulated.get(k)
        if hit and time.time() - hit[0] < strategy.TTL:
            return hit[1]
        out = _montecarlo(gw, horizon, team_id, risk, top)
        if len(w.simulated) > 32:
            w.simulated.clear()
        w.simulated[k] = (time.time(), out)
        return out

    def _montecarlo(gw, horizon, team_id, risk, top):
        """Simulated futures: for each leading option, the spread of your final rank and the odds it beats rolling the transfer."""
        def go(conn_data, client, tid):
            from .. import montecarlo, rank as rankmod, recommend as rec
            boot, fixtures, summaries, ready = conn_data
            r = strategy.build(conn_data, client, tid, gw, None, None, horizon, risk=risk)
            if not r.get("rank_model"):
                raise ValueError("rank model unavailable")
            _c, nxt = gw_context(boot["events"])
            scores = rec.score_players(boot, fixtures, summaries, ready, nxt, 38 - nxt + 1)
            f = rankmod.context(boot, summaries, client, tid)
            gws = list(range(r["horizon"][0], r["horizon"][1] + 1))
            picks0 = {p.element: p.sell_price for p in squadmod.load_squad(client, tid, boot).picks}
            if r["gw"] > nxt:   # a later gameweek starts from the squad you would hold then
                from .. import planner
                picks0 = dict(planner.simulate(squadmod.load_squad(client, tid, boot), {e["id"]: e for e in boot["elements"]}, [], nxt, [])[0][r["gw"] - 1]["carry"]["picks"])
            sims = montecarlo.run(boot, fixtures, summaries, scores, f, r["strategies"][:max(2, min(top, 10))], picks0, gws, nxt,
                                  rankmod.cached_scale(boot, summaries), stamp=rec.projections_at(),
                                  bench_gw=(r.get("bench_week") or {}).get("gw"),
                                  freehit_gw=(r.get("freehit_week") or {}).get("gw"))
            names = {s["id"]: s["label"] for s in r["strategies"]}
            for x in sims:
                x["label"] = names.get(x["id"], "Roll the transfer")
            return {"gw": r["gw"], "horizon": r["horizon"], "risk": risk, "sims": montecarlo.SIMS, "your_rank": f.rank, "options": sims}
        return w.call(go, team_id)

    @app.get("/api/decision/transfers")
    def api_decision_saved(gw: int | None = None, team_id: str | None = None):
        """The same with the plan you saved."""
        return api_decision_transfers({**w.state(w.team(team_id))["plan"], "gw": gw}, team_id)

    @app.post("/api/decision/transfers")
    def api_decision_transfers(body: dict = Body(...), team_id: str | None = None):
        """The two calls on the Transfers page: which transfer (if any), and whether this is the week for the Free Hit."""
        def go(conn_data, client, tid):
            gw = int(body["gw"]) if body.get("gw") else None
            moves, chips = body.get("transfers") or [], body.get("chips") or []
            r = strategy.build(conn_data, client, tid, gw, moves, chips, 5)
            ahead = [x for x in moves + chips if int(x["gw"]) >= r["next_gw"]]
            try:                             # the odds are worked out from your squad as it is, so only without a plan
                sims = None if ahead else api_montecarlo(r["gw"], 5, team_id, "balanced", 6)
            except Exception:
                logging.getLogger(__name__).exception("simulation unavailable")
                sims = None
            plan = decide.chip_plan(conn_data, client, tid, r["gw"])
            return {"gw": r["gw"], "transfer": decide.transfer(r, sims if isinstance(sims, dict) else None, strategy.HIT_MARGIN),
                    "freehit": decide.freehit(plan)}
        return w.call(go, team_id)

    @app.post("/api/decision/captain")
    def api_decision_captain(body: dict = Body(...), team_id: str | None = None):
        """Pick Team: who to captain from the eleven shown, and what it means for your rank."""
        def go(conn_data, client, tid):
            return decide.captain(conn_data, client, tid, int(body["gw"]), body.get("xi") or [], body.get("captain"), chip=body.get("chip"))
        return w.call(go, team_id)

    @app.get("/api/outlook")
    def api_outlook(team_id: str | None = None):
        """Your fifteen after this week's plan: keep or sell, and the coming weeks without a chip."""
        return w.call(outlook.cached, team_id, w.state(w.team(team_id))["plan"])

    @app.post("/api/workflow")
    def api_workflow(body: dict = Body(...), team_id: str | None = None):
        return w.call(workflow.plan, team_id, int(body["gw"]), body.get("transfers") or [], body.get("chips") or [])

    @app.get("/api/review")
    def api_review():
        """The latest gameweek review against the top 10k, written by `python -m fpl.study`."""
        return study.latest() or {}

    @app.get("/api/tiers")
    def api_tiers(tier: int = 10000, gw: int | None = None, team_id: str | None = None):
        """Your squad against what the top 10k / 100k actually hold (from the sampled rival squads)."""
        def go(conn_data, client, tid):
            from .. import rank as rankmod, recommend as rec, tiers
            from ..squad import load_squad
            boot, fixtures, summaries, ready = conn_data
            if tier not in tiers.TIERS:
                raise ValueError(f"tier must be one of {', '.join(map(str, tiers.TIERS))}")
            _c, nxt = gw_context(boot["events"])
            to = tiers.holdings(boot, tier)
            if not to:
                raise ValueError("no top-manager figures yet (LiveFPL not read, and no sample from scripts/sample_rivals)")
            scores = rec.score_players(boot, fixtures, summaries, ready, nxt, 38 - nxt + 1)
            ids = [p.element for p in load_squad(client, tid, boot).picks]
            out = tiers.compare(boot, scores, ids, to, rankmod.own(boot), gw or nxt)
            out["tier"] = tier
            fl = tiers.flow(boot, tier)
            out["flow"] = tiers.flow_lists(boot, fl, ids) if fl else None
            s = tiers.load()
            out["sample"] = {"top": len(s["top"]), "random": len(s["random"])} if s else None
            return out
        return w.call(go, team_id)

    @app.get("/api/modes")
    def api_modes(gw: int | None = None, horizon: int = 5, team_id: str | None = None):
        """The best move under each risk mode side by side: points, expected rank, risk (sd vs the field), and what changes."""
        def go(conn_data, client, tid):
            out = {}
            for m in rank.MODES:
                r = strategy.build(conn_data, client, tid, gw, None, None, horizon, risk=m)
                top = r["strategies"][0]
                out[m] = {"recommendation": r["recommendation"], "moves": [f"{x['out_name']} → {x['in_name']}" for x in top["moves"]],
                          "chip": top.get("chip"), "xp_gain": top.get("pts_score", top["score"]), "rank_gain": top["rank_gain"],
                          "rank_exp": top["rank_exp"], "rel_sd": top["rel_sd"], "gamma": rank.GAMMA[m]}
            return out
        return w.call(go, team_id)

    @app.get("/api/rank")
    def api_rank(gw: int | None = None, horizon: int = 5, team_id: str | None = None):
        """Backend view of your rank position: field model, edge over the average squad, risk, template holes, armband options."""
        def go(conn_data, client, tid):
            from .. import rank as rankmod, recommend as rec
            from ..squad import load_squad
            boot, fixtures, summaries, ready = conn_data
            _c, nxt = gw_context(boot["events"])
            g0 = gw or nxt
            gws = list(range(g0, min(38, g0 + max(1, min(horizon, 10)) - 1) + 1))
            scores = rec.score_players(boot, fixtures, summaries, ready, nxt, 38 - nxt + 1)
            ids = [p.element for p in load_squad(client, tid, boot).picks]
            f = rankmod.context(boot, summaries, client, tid)
            d = rankmod.diagnostics(boot, scores, ids, f, gws, rankmod.cached_scale(boot, summaries))
            d["captain_options"] = rankmod.captain_options(boot, scores, ids, f, gws[0], d["edge_total"], d["relative_sd"] ** 2)
            avg = {e["id"]: e["average_entry_score"] for e in boot["events"] if e.get("finished") and e.get("average_entry_score")}
            mine = [r["points"] - r.get("event_transfers_cost", 0) - avg[r["event"]]
                    for r in (client.history(tid) or {}).get("current", []) if r["event"] in avg][-5:]
            d["recent"] = {"weeks": len(mine), "per_gw": round(sum(mine) / len(mine), 1)} if mine else None
            d["after_gw"] = max(avg, default=0)
            d["projected_at"] = rec.projections_at()
            last = (home.build(conn_data, client, tid, light=True) or {}).get("last") or {}
            d["now"] = {"rank": last["overall_rank"], "gw": last["gw"], "provisional": not last["finished"]} if last.get("overall_rank") else None
            return d
        return w.call(go, team_id)

    w.simulate = api_montecarlo          # the start-up warm-up runs it too

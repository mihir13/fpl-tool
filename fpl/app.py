"""FastAPI app: JSON API + a light mobile-first page, installable as a PWA."""
from __future__ import annotations

import json
import threading
import logging
import time
from pathlib import Path

import requests
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import alerts, myteam, decide, study, model, imgcache, outlook, recommend, transfers as transfersmod, config, db, home, ingest, media, news, pitch, players, squad as squadmod, planner, prices, service, rank, strategy, ticker, workflow
from .client import FPLClient, FPLError

HERE = Path(__file__).parent
log = logging.getLogger(__name__)


def gw_context_(boot):
    from .squad import gw_context
    return gw_context(boot["events"])


def _note_chips(conn, tid: int) -> None:
    """Remember the chip weeks and transfers saved in your plan, so Home and the transfer call allow for them too."""
    if str(config.TEAM_ID or "").isdigit() and tid != int(config.TEAM_ID):
        return                                              # looking at someone else's team must not change your own
    plan = (db.get_meta(conn, f"state:{tid}") or {}).get("plan") or {}
    weeks = {c["chip"]: int(c["gw"]) for c in plan.get("chips", [])
             if isinstance(c, dict) and isinstance(c.get("chip"), str) and str(c.get("gw", "")).isdigit()}
    moves = [t for t in plan.get("transfers", [])
             if isinstance(t, dict) and all(str(t.get(k, "")).isdigit() for k in ("gw", "out", "in"))]
    squadmod.OVERRIDES["planned"] = {"team": tid, "chips": weeks, "transfers": moves} if weeks or moves else None


def create_app(conn=None, client=None) -> FastAPI:
    app = FastAPI(title="FPL Dugout")
    app.state.conn = conn or db.connect()
    app.state.client = client or FPLClient(impatient=True)
    ov = db.get_meta(app.state.conn, "overrides", {}) or {}
    squadmod.OVERRIDES.update(bank=ov.get("bank"), ft=ov.get("ft"),      # tenths of £m / free transfers
                              made=db.get_meta(app.state.conn, "made"))
    if str(config.TEAM_ID or "").isdigit():
        _note_chips(app.state.conn, int(config.TEAM_ID))          # before the prewarm below reads it
    templates = Jinja2Templates(directory=str(HERE / "templates"))
    templates.env.globals["meta"] = lambda: media.meta_json(app.state.conn)
    templates.env.globals["v"] = int(time.time())      # cache-buster for static css/js after each deploy/restart
    recommend.PROJ.update(hold=conn is None, data={}, at=None)      # (real app only) projections are saved; only the Recalculate button rebuilds them

    def _prewarm():          # compute the Home strategy once at startup so the first page load is fast
        try:
            tid = config.TEAM_ID
            if tid:
                d = home.build(service.load_ingested(app.state.conn), app.state.client, int(tid),
                               last_ingest=db.get_meta(app.state.conn, "last_ingest"), light=True)
                try:                                               # the Points page's score for the next GW, saved for instant loads
                    nxt = d["next_gw"]
                    workflow.plan(service.load_ingested(app.state.conn), app.state.client, int(tid), nxt, [], [])
                except Exception:
                    log.info("score prewarm skipped", exc_info=True)
                try:                                               # the Points page's transfer options + odds, so the first visit is instant
                    cd, tid_i = service.load_ingested(app.state.conn), int(tid)
                    for mode in ("balanced",):
                        strategy.build(cd, app.state.client, tid_i, nxt, [], [], 5, risk=mode)
                        mine = _state(tid_i)["plan"]                # what Home and Transfers ask for
                        strategy.build(cd, app.state.client, tid_i, nxt, mine.get("transfers"), mine.get("chips"), 5, risk=mode)
                    api_montecarlo(nxt, 5, tid, "balanced", 6)
                    decide.chip_plan(cd, app.state.client, tid_i, nxt)      # Home, Planner and Transfers read it
                except Exception:
                    log.info("strategy prewarm skipped", exc_info=True)
                m = json.loads(media.meta_json(app.state.conn))
                for p in d.get("lineup", []):                       # warm the image cache for your squad + all badges
                    imgcache.get("p", (m["p"].get(str(p["id"])) or [""])[0])
                for code in set(m["t"].values()):
                    imgcache.get("b", str(code))
        except Exception:
            log.info("prewarm skipped", exc_info=True)
    threading.Thread(target=_prewarm, daemon=True).start()
    from starlette.middleware.gzip import GZipMiddleware
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    @app.get("/img/{kind}/{code}")
    def img(kind: str, code: str):
        code = code.rsplit(".", 1)[0]
        hit = imgcache.get(kind, code)
        if not hit:
            raise HTTPException(404, "no image")
        return Response(hit[0], media_type=hit[1], headers={"Cache-Control": "public, max-age=31536000, immutable"})

    app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")

    def _tid(tid):
        if not tid:
            return None
        try:
            return int(tid)
        except (TypeError, ValueError):
            raise HTTPException(400, "team_id must be a number")

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "last_ingest": db.get_meta(app.state.conn, "last_ingest")}

    def pitch_call(fn, team_id, *args, **kw):
        tid = team_id or config.TEAM_ID
        if not tid:
            raise HTTPException(400, "Set FPL_TEAM_ID or pass ?team_id=")
        try:
            return fn(service.load_ingested(app.state.conn), app.state.client, int(tid), *args, **kw)
        except service.NoDataError as e:
            raise HTTPException(503, str(e))
        except (ValueError, KeyError, TypeError) as e:   # includes planner.PlanError
            if isinstance(e, json.JSONDecodeError):
                log.exception("unexpected JSON error")
            raise HTTPException(400, str(e))
        except FPLError as e:
            raise HTTPException(502, f"FPL API problem: {e}")

    @app.get("/api/pitch")
    def api_pitch(gw: int | None = None, team_id: str | None = None):
        return pitch_call(pitch.build, team_id, gw)

    @app.post("/api/pitch")
    def api_pitch_plan(body: dict = Body(...), team_id: str | None = None):
        return pitch_call(pitch.build, team_id, body.get("gw"), body.get("transfers") or [], body.get("chips") or [])

    @app.get("/api/settings")
    def api_settings(team_id: str | None = None):
        tid = team_id or config.TEAM_ID
        out = {"team_id": tid or "", "overrides": {"bank": None if squadmod.OVERRIDES["bank"] is None else squadmod.OVERRIDES["bank"] / 10,
                                                   "ft": squadmod.OVERRIDES["ft"]},
               "last_ingest": db.get_meta(app.state.conn, "last_ingest"),
               "last_price_ingest": db.get_meta(app.state.conn, "last_price_ingest"),
               "ready_gw": db.get_meta(app.state.conn, "ready_gw", 0), "derived": None}
        if tid:
            try:
                boot = service.load_ingested(app.state.conn)[0]
                sq = squadmod.load_squad(app.state.client, _tid(tid), boot, use_overrides=False)
                out["derived"] = {"bank": sq.bank / 10, "ft": sq.free_transfers, "next_gw": sq.next_gw}
            except (service.NoDataError, FPLError, ValueError):
                pass
        return out

    @app.post("/api/settings")
    def api_settings_set(body: dict = Body(...)):
        bank, ft = body.get("bank"), body.get("ft")
        try:
            bank = None if bank in (None, "") else round(float(bank) * 10)
            ft = None if ft in (None, "") else int(ft)
        except (TypeError, ValueError):
            raise HTTPException(400, "bank must be a number and free transfers a whole number")
        if bank is not None and not 0 <= bank <= 1000:
            raise HTTPException(400, "bank must be between 0 and 100 (£m)")
        if ft is not None and not 0 <= ft <= 5:
            raise HTTPException(400, "free transfers must be 0-5")
        squadmod.OVERRIDES.update(bank=bank, ft=ft)
        db.set_meta(app.state.conn, "overrides", {"bank": bank, "ft": ft})
        return {"ok": True}

    def _made(conn_data, client, tid):
        boot = conn_data[0]
        names = {e["id"]: e["web_name"] for e in boot["elements"]}
        nxt = squadmod.gw_context(boot["events"])[1]
        m = squadmod.OVERRIDES.get("made")
        moves = m["transfers"] if m and m["team"] == tid and m["gw"] == nxt else []
        return {"gw": nxt, "moves": [dict(x, out_name=names.get(x["out"]), in_name=names.get(x["in"])) for x in moves]}

    @app.get("/api/made")
    def api_made(team_id: str | None = None):
        return pitch_call(_made, team_id)

    @app.post("/api/made")
    def api_made_set(body: dict = Body(...), team_id: str | None = None):
        """Record transfers already confirmed on FPL for the coming gameweek ({"gw", "transfers"}), or {"clear": true}."""
        def go(conn_data, client, tid):
            from . import planner
            boot = conn_data[0]
            nxt = squadmod.gw_context(boot["events"])[1]
            if body.get("clear"):
                made = None
            else:
                if int(body["gw"]) != nxt:
                    raise ValueError(f"Only transfers for GW{nxt} can be marked as made")
                new = [{"out": int(t["out"]), "in": int(t["in"])} for t in body.get("transfers") or []]
                if not new:
                    raise ValueError("No transfers to record")
                # check position, budget and club limit against the squad including anything already recorded
                planner.simulate(squadmod.load_squad(client, tid, boot), {e["id"]: e for e in boot["elements"]},
                                 [dict(t, gw=nxt) for t in new], nxt, [])
                old = squadmod.OVERRIDES.get("made")
                old = old["transfers"] if old and old["team"] == tid and old["gw"] == nxt else []
                made = {"team": tid, "gw": nxt, "transfers": old + new}
            squadmod.OVERRIDES["made"] = made
            db.set_meta(app.state.conn, "made", made)
            return _made(conn_data, client, tid)
        return pitch_call(go, team_id)

    state_lock = threading.Lock()

    def _state(tid):
        return db.get_meta(app.state.conn, f"state:{tid}") or {"rev": 0, "plan": {"transfers": [], "chips": []}, "lineup": {}}

    def _team(team_id):
        tid = team_id or config.TEAM_ID
        if not tid:
            raise HTTPException(400, "Set FPL_TEAM_ID or pass ?team_id=")
        try:
            return int(tid)
        except ValueError:
            raise HTTPException(400, "team_id must be a number") from None

    @app.get("/api/state")
    def api_state(team_id: str | None = None):
        """Your transfer plan and picked lineups, so every device shows the same."""
        return _state(_team(team_id))

    @app.post("/api/state")
    def api_state_save(body: dict = Body(...), team_id: str | None = None):
        tid = _team(team_id)
        plan, lineup = body.get("plan"), body.get("lineup")
        if not (isinstance(plan, dict) and isinstance(plan.get("transfers"), list) and isinstance(plan.get("chips"), list)
                and isinstance(lineup, dict) and len(json.dumps([plan, lineup])) <= 50_000):
            raise HTTPException(400, "Malformed plan or lineup")
        with state_lock:
            cur = _state(tid)
            if body.get("rev") != cur["rev"]:                  # saved from another device since: the caller takes ours
                raise HTTPException(409, cur)
            new = {"rev": cur["rev"] + 1, "plan": {"transfers": plan["transfers"], "chips": plan["chips"]}, "lineup": lineup}
            new["checks"] = myteam.keep_checks(cur, new)       # a tick only stands while that part of the team is unchanged
            db.set_meta(app.state.conn, f"state:{tid}", new)
            _note_chips(app.state.conn, tid)
        return {"rev": new["rev"]}

    @app.post("/api/checks")
    def api_checks(body: dict = Body(...), team_id: str | None = None):
        """Tick or untick one line of the deadline checklist: {"gw", "item", "done"}."""
        def go(conn_data, client, tid):
            gw, item = squadmod.gw_context(conn_data[0]["events"])[1], body.get("item")
            if item not in myteam.ITEMS or body.get("gw") != gw:
                raise ValueError(f"Only GW{gw}'s transfers, captain, bench and chip can be ticked")
            with state_lock:
                s = _state(tid)
                ch = myteam.checks(s, gw)
                done = [k for k in myteam.ITEMS if (k in ch["done"] or k == item) and (k != item or body.get("done"))]
                s["checks"] = {**ch, "done": done}
                db.set_meta(app.state.conn, f"state:{tid}", s)
            return s["checks"]
        return pitch_call(go, team_id)

    @app.post("/api/myteam/read")
    def api_myteam_read(body: dict = Body(...), team_id: str | None = None):
        """Names typed or pasted from FPL -> players. Saves nothing."""
        def go(conn_data, client, tid):
            boot = conn_data[0]
            sq = squadmod.load_squad(client, tid, boot)
            mine = myteam.fielded(sq, _state(tid), {e["id"]: e for e in boot["elements"]}) | {k.element for k in sq.picks}
            return {**myteam.parse(str(body.get("text") or ""), boot, mine), "gw": sq.next_gw}
        return pitch_call(go, team_id)

    @app.post("/api/myteam")
    def api_myteam(body: dict = Body(...), team_id: str | None = None):
        """Record the team you set on FPL: {"ids": fifteen in order, "c", "v", "chip", "drop_later"}."""
        def go(conn_data, client, tid):
            boot = conn_data[0]
            with state_lock:
                cur = _state(tid)
                try:
                    new = myteam.build(squadmod.load_squad(client, tid, boot), boot, cur, [int(i) for i in body.get("ids") or []],
                                       int(body.get("c") or 0), int(body.get("v") or 0), body.get("chip") or None, bool(body.get("drop_later")))
                except myteam.LaterPlans as e:
                    raise HTTPException(409, str(e))
                new["rev"] = cur["rev"] + 1
                db.set_meta(app.state.conn, f"state:{tid}", new)
                _note_chips(app.state.conn, tid)
            return new
        return pitch_call(go, team_id)

    @app.get("/api/alerts")
    def api_alerts():
        s = db.get_meta(app.state.conn, alerts.KEY)
        return {"on": bool(s), "url": s["url"] if s else None}

    @app.post("/api/alerts")
    def api_alerts_set(body: dict = Body(...)):
        """{"on": true, "url": optional ntfy channel}, {"on": false} or {"test": true}."""
        if body.get("test"):
            s = db.get_meta(app.state.conn, alerts.KEY)
            if not s:
                raise HTTPException(400, "Alerts are off")
            try:
                alerts.send(s["url"], "FPL Dugout", "Test alert: your phone is connected.")
            except requests.RequestException:
                raise HTTPException(502, "Could not reach the alert service. Try again in a minute.")
        elif body.get("on"):
            try:
                alerts.enable(app.state.conn, body.get("url"))
            except ValueError as e:
                raise HTTPException(400, str(e))
        else:
            db.set_meta(app.state.conn, alerts.KEY, None)
        return api_alerts()

    @app.post("/api/refresh")
    def api_refresh():
        try:
            return ingest.run_prices(app.state.client, app.state.conn)
        except FPLError as e:
            raise HTTPException(502, f"FPL API problem: {e}")


    @app.get("/transfers", response_class=HTMLResponse)
    def transfers_page(request: Request, team_id: str | None = None):
        return templates.TemplateResponse(request, "transfers.html", {"team_id": team_id or config.TEAM_ID or ""})

    @app.get("/pick", response_class=HTMLResponse)
    def pick_page(request: Request, team_id: str | None = None):
        return templates.TemplateResponse(request, "pick.html", {"team_id": team_id or config.TEAM_ID or ""})

    @app.get("/api/transfers")
    def api_transfers(team_id: str | None = None):
        return pitch_call(transfersmod.build, team_id)

    @app.get("/players", response_class=HTMLResponse)
    def players_page(request: Request, team_id: str | None = None):
        return templates.TemplateResponse(request, "players.html", {"team_id": team_id or config.TEAM_ID or ""})

    @app.get("/api/players")
    def api_players(team_id: str | None = None):
        return pitch_call(players.build, team_id)

    @app.get("/api/outlook")
    def api_outlook(team_id: str | None = None):
        """Your fifteen after this week's plan: keep or sell, and the coming weeks without a chip."""
        return pitch_call(outlook.cached, team_id, _state(_team(team_id))["plan"])

    @app.get("/api/compare")
    def api_compare(a: int, b: int, team_id: str | None = None):
        return pitch_call(lambda cd, client, tid: outlook.compare(cd, client, a, b), team_id)

    @app.get("/api/news")
    def api_news(team_id: str | None = None):
        tid = team_id or config.TEAM_ID
        try:
            boot = service.load_ingested(app.state.conn)[0]
            ids = set()
            if tid:
                from .squad import load_squad
                ids = {p.element for p in load_squad(app.state.client, _tid(tid), boot).picks}
            return news.build(app.state.conn, boot, ids)
        except service.NoDataError as e:
            raise HTTPException(503, str(e))
        except FPLError as e:
            raise HTTPException(502, f"FPL API problem: {e}")



    @app.get("/api/ticker")
    def api_ticker(start: int | None = None, n: int = 8, team_id: str | None = None):
        tid = team_id or config.TEAM_ID
        try:
            return ticker.build(service.load_ingested(app.state.conn), app.state.client,
                                _tid(tid), start, n)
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
            return prices.build(service.load_ingested(app.state.conn), app.state.conn, app.state.client,
                                _tid(tid))
        except service.NoDataError as e:
            raise HTTPException(503, str(e))
        except FPLError as e:
            raise HTTPException(502, f"FPL API problem: {e}")

    @app.get("/api/prices/history")
    def api_price_history(element: int):
        try:
            return prices.history(app.state.conn, service.load_ingested(app.state.conn)[0], element)
        except service.NoDataError as e:
            raise HTTPException(503, str(e))
        except ValueError as e:
            raise HTTPException(404, str(e))


    @app.get("/api/strategies")
    def api_strategies(gw: int | None = None, horizon: int = 5, team_id: str | None = None, risk: str = "balanced"):
        return pitch_call(strategy.build, team_id, gw, None, None, horizon, risk=risk)

    @app.get("/api/chips")
    def api_chips(gw: int | None = None, horizon: int = 5, team_id: str | None = None):
        """When to play each chip you still hold: your gain, minus what the field gains from the chips it plays that week."""
        def go(conn_data, client, tid):
            plan = decide.chip_plan(conn_data, client, tid, gw, horizon)
            plan["decision"] = decide.chip(plan)
            return plan
        return pitch_call(go, team_id)

    _MC: dict = {}

    @app.get("/api/montecarlo")
    def api_montecarlo(gw: int | None = None, horizon: int = 5, team_id: str | None = None, risk: str = "balanced", top: int = 6):
        import time
        k = (_team(team_id), gw, horizon, risk, top, recommend.projections_at(), squadmod.stamp())
        hit = _MC.get(k)
        if hit and time.time() - hit[0] < strategy.TTL:
            return hit[1]
        out = _montecarlo(gw, horizon, team_id, risk, top)
        if len(_MC) > 32:
            _MC.clear()
        _MC[k] = (time.time(), out)
        return out

    def _montecarlo(gw, horizon, team_id, risk, top):
        """Simulated futures: for each leading option, the spread of your final rank and the odds it beats rolling the transfer."""
        def go(conn_data, client, tid):
            from . import montecarlo, rank as rankmod, recommend as rec
            boot, fixtures, summaries, ready = conn_data
            r = strategy.build(conn_data, client, tid, gw, None, None, horizon, risk=risk)
            if not r.get("rank_model"):
                raise ValueError("rank model unavailable")
            _c, nxt = gw_context_(boot)
            scores = rec.score_players(boot, fixtures, summaries, ready, nxt, 38 - nxt + 1)
            f = rankmod.context(boot, summaries, client, tid)
            gws = list(range(r["horizon"][0], r["horizon"][1] + 1))
            picks0 = {p.element: p.sell_price for p in squadmod.load_squad(client, tid, boot).picks}
            if r["gw"] > nxt:   # a later gameweek starts from the squad you would hold then
                from . import planner
                picks0 = dict(planner.simulate(squadmod.load_squad(client, tid, boot), {e["id"]: e for e in boot["elements"]}, [], nxt, [])[0][r["gw"] - 1]["carry"]["picks"])
            sims = montecarlo.run(boot, fixtures, summaries, scores, f, r["strategies"][:max(2, min(top, 10))], picks0, gws, nxt,
                                  rankmod.cached_scale(boot, summaries), stamp=rec.projections_at(),
                                  bench_gw=(r.get("bench_week") or {}).get("gw"),
                                  freehit_gw=(r.get("freehit_week") or {}).get("gw"))
            names = {s["id"]: s["label"] for s in r["strategies"]}
            for x in sims:
                x["label"] = names.get(x["id"], "Roll the transfer")
            return {"gw": r["gw"], "horizon": r["horizon"], "risk": risk, "sims": montecarlo.SIMS, "your_rank": f.rank, "options": sims}
        return pitch_call(go, team_id)

    @app.get("/api/decision/transfers")
    def api_decision_saved(gw: int | None = None, team_id: str | None = None):
        """The same with the plan you saved."""
        return api_decision_transfers({**_state(_team(team_id))["plan"], "gw": gw}, team_id)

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
        return pitch_call(go, team_id)

    @app.post("/api/decision/captain")
    def api_decision_captain(body: dict = Body(...), team_id: str | None = None):
        """Pick Team: who to captain from the eleven shown, and what it means for your rank."""
        def go(conn_data, client, tid):
            return decide.captain(conn_data, client, tid, int(body["gw"]), body.get("xi") or [], body.get("captain"), chip=body.get("chip"))
        return pitch_call(go, team_id)

    @app.get("/api/review")
    def api_review():
        """The latest gameweek review against the top 10k, written by `python -m fpl.study`."""
        return study.latest() or {}

    @app.get("/api/tiers")
    def api_tiers(tier: int = 10000, gw: int | None = None, team_id: str | None = None):
        """Your squad against what the top 10k / 100k actually hold (from the sampled rival squads)."""
        def go(conn_data, client, tid):
            from . import rank as rankmod, recommend as rec, tiers
            from .squad import gw_context, load_squad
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
        return pitch_call(go, team_id)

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
        return pitch_call(go, team_id)

    @app.get("/api/player/{pid}")
    def api_player(pid: int):
        """Everything the player card shows beyond the pitch data: last results, season totals, next fixtures."""
        try:
            boot, fixtures, summaries, ready = service.load_ingested(app.state.conn)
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
        from . import cards
        return {"id": pid, "last": last, "next": nxt, "cards": cards.of(el, cards.played(fixtures)),
                "season": {"points": el["total_points"], "ppg": f_("points_per_game"), "minutes": el["minutes"], "starts": el.get("starts"),
                           "goals": el["goals_scored"], "assists": el["assists"], "clean_sheets": el["clean_sheets"], "bonus": el["bonus"],
                           "xg": f_("expected_goals"), "xa": f_("expected_assists"), "ict": f_("ict_index"), "saves": el.get("saves"),
                           "yellow": el["yellow_cards"], "red": el["red_cards"]},
                "price": {"now": el["now_cost"] / 10, "since_start": el["cost_change_start"] / 10, "this_gw": el["cost_change_event"] / 10,
                          "in": el["transfers_in_event"], "out": el["transfers_out_event"]}}

    @app.get("/api/profile/{pid}")
    def api_profile(pid: int):
        from . import profile as profilemod
        try:
            return profilemod.build(service.load_ingested(app.state.conn), pid)
        except service.NoDataError as e:
            raise HTTPException(503, str(e))
        except profilemod.UnknownPlayer:
            raise HTTPException(404, "unknown player")

    @app.get("/player/{pid}", response_class=HTMLResponse)
    def player_page(request: Request, pid: int, team_id: str | None = None):
        return templates.TemplateResponse(request, "player.html", {"team_id": team_id or config.TEAM_ID or "", "pid": pid})

    @app.get("/api/explain/{pid}")
    def api_explain(pid: int, gw: int | None = None):
        try:
            boot, fixtures, summaries, ready = service.load_ingested(app.state.conn)
        except service.NoDataError as e:
            raise HTTPException(503, str(e))
        from .squad import gw_context
        _cur, nxt = gw_context(boot["events"])
        gw = gw or nxt
        if pid not in {e["id"] for e in boot["elements"]} or not nxt <= gw <= 38:
            raise HTTPException(400, f"unknown player or gameweek (GW{nxt}-38)")
        return model.explain(boot, fixtures, summaries, nxt, pid, gw)

    @app.get("/api/rank")
    def api_rank(gw: int | None = None, horizon: int = 5, team_id: str | None = None):
        """Backend view of your rank position: field model, edge over the average squad, risk, template holes, armband options."""
        def go(conn_data, client, tid):
            from . import rank as rankmod, recommend as rec
            from .squad import gw_context, load_squad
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
        return pitch_call(go, team_id)

    @app.post("/api/workflow")
    def api_workflow(body: dict = Body(...), team_id: str | None = None):
        return pitch_call(workflow.plan, team_id, int(body["gw"]), body.get("transfers") or [], body.get("chips") or [])

    @app.post("/api/strategies")
    def api_strategies_plan(body: dict = Body(...), team_id: str | None = None):
        return pitch_call(strategy.build, team_id, body.get("gw"), body.get("transfers") or [],
                          body.get("chips") or [], int(body.get("horizon") or 5), risk=body.get("risk") or "balanced")


    def _proj_state():
        at = recommend.projections_at()
        row = app.state.conn.execute("SELECT MAX(fetched_at) FROM snapshots WHERE name='element_summary'").fetchone()
        newest = row[0] if row else None
        news_ = _news_since(at) if at else []
        return {"at": at, "stale": bool(at and newest and newest > at) or bool(news_), "news": news_}

    def _news_since(at: str) -> list[str]:
        """Players whose availability changed after the projections were made (most owned first): those figures are out of date."""
        boot = db.latest_snapshot(app.state.conn, "bootstrap")
        if not boot:
            return []
        ids = {r[0] for r in app.state.conn.execute(
            "SELECT element FROM news_log WHERE ts>? AND (status IS NOT old_status OR chance IS NOT old_chance OR status='s')", (at,))}
        ids &= set(ingest.relevant_players(boot["elements"]))
        els = sorted((e for e in boot["elements"] if e["id"] in ids), key=lambda e: -float(e.get("selected_by_percent") or 0))
        return [e["web_name"] for e in els]

    @app.get("/api/projections")
    def api_projections():
        return _proj_state()

    @app.post("/api/projections/refresh")
    def api_projections_refresh():
        recommend.reset_projections()
        home._CACHE.clear()
        strategy.clear_cache()
        _MC.clear()
        outlook._CACHE.clear()
        players._CACHE.clear()
        _prewarm()
        return _proj_state()

    @app.get("/api/status")
    def api_status():
        try:
            return home.status(service.load_ingested(app.state.conn)[0])
        except service.NoDataError as e:
            raise HTTPException(503, str(e))

    @app.get("/api/home")
    def api_home(team_id: str | None = None, full: bool = False):
        saved = _state(_team(team_id)) if (team_id or config.TEAM_ID) else {}
        return pitch_call(home.build, team_id, last_ingest=db.get_meta(app.state.conn, "last_ingest"), light=not full,
                          saved=saved)

    @app.get("/strategy", response_class=HTMLResponse)
    def strategy_page(request: Request, team_id: str | None = None):
        return templates.TemplateResponse(request, "strategy.html", {"team_id": team_id or config.TEAM_ID or ""})

    @app.get("/team", response_class=HTMLResponse)
    def team_page(request: Request, team_id: str | None = None):
        return templates.TemplateResponse(request, "team.html", {"team_id": team_id or config.TEAM_ID or ""})

    # old pages were merged into Home / Team / Players: keep bookmarks and installed-app links working
    for old, new in (("/planner", "/transfers"), ("/strategies", "/transfers#tab=suggest"), ("/live", "/"),
                     ("/prices", "/players#prices"), ("/news", "/players#injuries"), ("/settings", "/#settings")):
        app.add_api_route(old, (lambda target: (lambda: RedirectResponse(target, status_code=307)))(new),
                          methods=["GET"], include_in_schema=False)

    @app.get("/", response_class=HTMLResponse)
    def home_page(request: Request, team_id: str | None = None):
        return templates.TemplateResponse(request, "home.html", {"team_id": team_id or config.TEAM_ID or ""})


    @app.get("/manifest.webmanifest")
    def manifest():
        return JSONResponse({
            "name": "FPL Dugout", "short_name": "Dugout", "start_url": "/", "display": "standalone",
            "background_color": "#0f1115", "theme_color": "#0f1115",
            "icons": [{"src": "/static/icon.svg", "sizes": "any", "type": "image/svg+xml",
                       "purpose": "any maskable"}]},
            media_type="application/manifest+json")

    @app.get("/sw.js")
    def sw():
        return HTMLResponse((HERE / "static" / "sw.js").read_text(), media_type="application/javascript")

    return app


def get_app() -> FastAPI:  # uvicorn --factory fpl.app:get_app
    return create_app()

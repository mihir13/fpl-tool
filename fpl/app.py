"""FastAPI app: JSON API + a light mobile-first page, installable as a PWA."""
from __future__ import annotations

from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import config, db, home, live, news, pitch, planner, prices, service, strategy, ticker
from .client import FPLClient, FPLError

HERE = Path(__file__).parent


def create_app(conn=None, client=None) -> FastAPI:
    app = FastAPI(title="FPL tool")
    app.state.conn = conn or db.connect()
    app.state.client = client or FPLClient()
    templates = Jinja2Templates(directory=str(HERE / "templates"))
    app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")

    def run(team_id, bank, ft):
        if not team_id:
            raise HTTPException(400, "Set FPL_TEAM_ID or pass ?team_id=")
        try:
            return service.analyse(app.state.conn, app.state.client, int(team_id),
                                   None if bank is None else round(bank * 10), ft)
        except service.NoDataError as e:
            raise HTTPException(503, str(e))
        except FPLError as e:
            raise HTTPException(502, f"FPL API problem: {e}")

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "last_ingest": db.get_meta(app.state.conn, "last_ingest")}

    @app.get("/api/analysis")
    def api_analysis(team_id: str | None = None, bank: float | None = None, ft: int | None = None):
        return run(team_id or config.TEAM_ID, bank, ft)

    def pitch_call(fn, team_id, *args, **kw):
        tid = team_id or config.TEAM_ID
        if not tid:
            raise HTTPException(400, "Set FPL_TEAM_ID or pass ?team_id=")
        try:
            return fn(service.load_ingested(app.state.conn), app.state.client, int(tid), *args, **kw)
        except service.NoDataError as e:
            raise HTTPException(503, str(e))
        except (ValueError, KeyError, TypeError) as e:   # includes planner.PlanError
            raise HTTPException(400, str(e))
        except FPLError as e:
            raise HTTPException(502, f"FPL API problem: {e}")

    @app.get("/api/pitch")
    def api_pitch(gw: int | None = None, team_id: str | None = None):
        return pitch_call(pitch.build, team_id, gw)

    @app.post("/api/pitch")
    def api_pitch_plan(body: dict = Body(...), team_id: str | None = None):
        return pitch_call(pitch.build, team_id, body.get("gw"), body.get("transfers") or [], body.get("chips") or [])

    @app.get("/api/live")
    def api_live(gw: int | None = None, team_id: str | None = None):
        return pitch_call(live.build, team_id, gw)

    @app.get("/api/news")
    def api_news(team_id: str | None = None):
        tid = team_id or config.TEAM_ID
        try:
            boot = service.load_ingested(app.state.conn)[0]
            ids = set()
            if tid:
                from .squad import load_squad
                ids = {p.element for p in load_squad(app.state.client, int(tid), boot).picks}
            return news.build(app.state.conn, boot, ids)
        except service.NoDataError as e:
            raise HTTPException(503, str(e))
        except FPLError as e:
            raise HTTPException(502, f"FPL API problem: {e}")

    @app.get("/live", response_class=HTMLResponse)
    def live_page(request: Request, team_id: str | None = None):
        return templates.TemplateResponse(request, "live.html", {"team_id": team_id or config.TEAM_ID or ""})

    @app.get("/news", response_class=HTMLResponse)
    def news_page(request: Request, team_id: str | None = None):
        return templates.TemplateResponse(request, "news.html", {"team_id": team_id or config.TEAM_ID or ""})

    @app.get("/api/ticker")
    def api_ticker(start: int | None = None, n: int = 8, team_id: str | None = None):
        tid = team_id or config.TEAM_ID
        try:
            return ticker.build(service.load_ingested(app.state.conn), app.state.client,
                                int(tid) if tid else None, start, n)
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
                                int(tid) if tid else None)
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

    @app.get("/prices", response_class=HTMLResponse)
    def prices_page(request: Request, team_id: str | None = None):
        return templates.TemplateResponse(request, "prices.html", {"team_id": team_id or config.TEAM_ID or ""})

    @app.get("/api/strategies")
    def api_strategies(gw: int | None = None, horizon: int = 5, team_id: str | None = None):
        return pitch_call(strategy.build, team_id, gw, None, None, horizon)

    @app.post("/api/strategies")
    def api_strategies_plan(body: dict = Body(...), team_id: str | None = None):
        return pitch_call(strategy.build, team_id, body.get("gw"), body.get("transfers") or [],
                          body.get("chips") or [], int(body.get("horizon") or 5))

    @app.get("/strategies", response_class=HTMLResponse)
    def strategies_page(request: Request, team_id: str | None = None):
        return templates.TemplateResponse(request, "strategies.html", {"team_id": team_id or config.TEAM_ID or ""})

    @app.post("/api/candidates")
    def api_candidates(body: dict = Body(...), team_id: str | None = None):
        return pitch_call(pitch.candidates, team_id, int(body["gw"]), body.get("transfers") or [],
                          int(body["out"]), body.get("q") or "", chips=body.get("chips") or [])

    @app.get("/api/status")
    def api_status():
        try:
            return home.status(service.load_ingested(app.state.conn)[0])
        except service.NoDataError as e:
            raise HTTPException(503, str(e))

    @app.get("/api/home")
    def api_home(team_id: str | None = None):
        return pitch_call(home.build, team_id, last_ingest=db.get_meta(app.state.conn, "last_ingest"))

    @app.get("/", response_class=HTMLResponse)
    def home_page(request: Request, team_id: str | None = None):
        return templates.TemplateResponse(request, "home.html", {"team_id": team_id or config.TEAM_ID or ""})

    @app.get("/planner", response_class=HTMLResponse)
    def planner_page(request: Request, team_id: str | None = None):
        return templates.TemplateResponse(request, "pitch.html", {"team_id": team_id or config.TEAM_ID or ""})

    @app.get("/analysis", response_class=HTMLResponse)
    def index(request: Request, team_id: str | None = None, bank: float | None = None, ft: int | None = None):
        tid = team_id or config.TEAM_ID
        ctx = {"data": None, "error": None, "team_id": tid or "", "bank": bank, "ft": ft}
        if not tid:
            ctx["error"] = "Enter your FPL team ID (the number in your team page URL)."
        else:
            try:
                ctx["data"] = run(tid, bank, ft)
            except HTTPException as e:
                ctx["error"] = e.detail
        return templates.TemplateResponse(request, "index.html", ctx)

    @app.get("/manifest.webmanifest")
    def manifest():
        return JSONResponse({
            "name": "FPL tool", "short_name": "FPL", "start_url": "/", "display": "standalone",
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

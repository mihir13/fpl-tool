"""FastAPI app: a JSON API and light, mobile-first pages, installable on a phone. The addresses live in fpl/routes."""
from __future__ import annotations

import threading
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.gzip import GZipMiddleware

from . import config, db, media, recommend, squad as squadmod
from .client import FPLClient
from .routes import advice, market, pages, system, team
from .web import Web

HERE = Path(__file__).parent


def create_app(conn=None, client=None) -> FastAPI:
    """conn and client are passed in by tests; the real app opens its own and keeps itself up to date."""
    real = conn is None
    app = FastAPI(title="FPL Dugout")
    templates = Jinja2Templates(directory=str(HERE / "templates"))
    w = Web(conn or db.connect(), client or FPLClient(impatient=True), templates, real)
    app.state.check_ingest = w.check_ingest
    templates.env.globals["meta"] = lambda: media.meta_json(w.conn)
    templates.env.globals["v"] = int(time.time())      # cache-buster for static css/js after each deploy/restart

    ov = db.get_meta(w.conn, "overrides", {}) or {}
    squadmod.OVERRIDES.update(bank=ov.get("bank"), ft=ov.get("ft"), made=db.get_meta(w.conn, "made"))      # tenths of £m / free transfers
    if str(config.TEAM_ID or "").isdigit():
        w.note_chips(int(config.TEAM_ID))          # before the warm-up below reads it
    # (real app only) projections are saved; a finished ingest, a change in player fitness or Recalculate rebuilds them
    recommend.PROJ.update(hold=real, data={}, at=None)

    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")
    for topic in (pages, team, advice, market, system):
        topic.register(app, w)

    threading.Thread(target=w.warm_up, daemon=True).start()
    if real:
        threading.Thread(target=w.watch_ingest, daemon=True).start()
    return app


def get_app() -> FastAPI:  # uvicorn --factory fpl.app:get_app
    return create_app()

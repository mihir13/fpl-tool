"""The app itself: health, refreshing data and projections, and images."""
from __future__ import annotations

from fastapi import HTTPException
from fastapi.responses import Response

from .. import db, home, imgcache, ingest, recommend, service
from ..client import FPLError


def register(app, w) -> None:
    @app.get("/healthz")
    def healthz():
        return {"ok": True, "last_ingest": db.get_meta(w.conn, "last_ingest")}

    @app.get("/api/status")
    def api_status():
        try:
            return home.status(service.load_ingested(w.conn)[0])
        except service.NoDataError as e:
            raise HTTPException(503, str(e))

    @app.post("/api/refresh")
    def api_refresh():
        try:
            return ingest.run_prices(w.client, w.conn)
        except FPLError as e:
            raise HTTPException(502, f"FPL API problem: {e}")

    def _proj_state():
        at = recommend.projections_at()
        row = w.conn.execute("SELECT MAX(fetched_at) FROM snapshots WHERE name='element_summary'").fetchone()
        newest = row[0] if row else None
        news_ = _news_since(at) if at else []
        return {"at": at, "stale": bool(at and newest and newest > at) or bool(news_), "news": news_}

    def _news_since(at: str) -> list[str]:
        """Players whose availability changed after the projections were made (most owned first): those figures are out of date."""
        boot = db.latest_snapshot(w.conn, "bootstrap")
        if not boot:
            return []
        ids = {r[0] for r in w.conn.execute(
            "SELECT element FROM news_log WHERE ts>? AND (status IS NOT old_status OR chance IS NOT old_chance OR status='s')", (at,))}
        ids &= set(ingest.relevant_players(boot["elements"]))
        els = sorted((e for e in boot["elements"] if e["id"] in ids), key=lambda e: -float(e.get("selected_by_percent") or 0))
        return [e["web_name"] for e in els]

    @app.get("/api/projections")
    def api_projections():
        return _proj_state()

    @app.post("/api/projections/refresh")
    def api_projections_refresh():
        w.rebuild()
        return _proj_state()

    @app.get("/img/{kind}/{code}")
    def img(kind: str, code: str):
        code = code.rsplit(".", 1)[0]
        hit = imgcache.get(kind, code)
        if not hit:
            raise HTTPException(404, "no image")
        return Response(hit[0], media_type=hit[1], headers={"Cache-Control": "public, max-age=31536000, immutable"})

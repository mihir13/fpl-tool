"""The pages, old addresses that moved, and what makes the site installable."""
from __future__ import annotations

from pathlib import Path

from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from .. import config

STATIC = Path(__file__).parent.parent / "static"
PAGES = {"/": "home.html", "/team": "team.html", "/pick": "pick.html", "/transfers": "transfers.html", "/players": "players.html",
         "/strategy": "strategy.html"}
# old pages were merged into Home / Team / Players: keep bookmarks and installed-app links working
MOVED = {"/planner": "/transfers", "/strategies": "/transfers#tab=suggest", "/live": "/", "/prices": "/players#prices",
         "/news": "/players#injuries", "/settings": "/#settings"}


def register(app, w) -> None:
    def page(template: str):
        def show(request: Request, team_id: str | None = None):
            return w.templates.TemplateResponse(request, template, {"team_id": team_id or config.TEAM_ID or ""})
        return show

    for path, template in PAGES.items():
        app.add_api_route(path, page(template), methods=["GET"], response_class=HTMLResponse)
    for old, new in MOVED.items():
        app.add_api_route(old, (lambda target: (lambda: RedirectResponse(target, status_code=307)))(new), methods=["GET"], include_in_schema=False)

    @app.get("/player/{pid}", response_class=HTMLResponse)
    def player_page(request: Request, pid: int, team_id: str | None = None):
        return w.templates.TemplateResponse(request, "player.html", {"team_id": team_id or config.TEAM_ID or "", "pid": pid})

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
        return HTMLResponse((STATIC / "sw.js").read_text(), media_type="application/javascript")

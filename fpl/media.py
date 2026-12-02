"""Compact id -> image-code lookup embedded in every page, so any list can show player photos and club badges."""
from __future__ import annotations

import json

from . import db

_CACHE: dict = {}


def build(boot: dict) -> dict:
    return {"p": {str(e["id"]): [str(e.get("photo", "")).split(".")[0], e.get("team_code", e["team"])] for e in boot["elements"]},
            "t": {t["short_name"]: t.get("code", t["id"]) for t in boot["teams"]}}


def meta_json(conn) -> str:
    """JSON for the page; rebuilt only when the stored bootstrap changes."""
    row = conn.execute("SELECT MAX(fetched_at) FROM snapshots WHERE name='bootstrap'").fetchone()
    token = row[0] if row else None
    if token is None:
        return "{}"
    if _CACHE.get("token") != token:
        boot = db.latest_snapshot(conn, "bootstrap")
        _CACHE.update(token=token, json=json.dumps(build(boot), separators=(",", ":")) if boot else "{}")
    return _CACHE["json"]

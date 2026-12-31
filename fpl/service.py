"""The ingested data every page works from."""
from __future__ import annotations

from . import db


class NoDataError(RuntimeError):
    pass


def load_ingested(conn):
    boot = db.latest_snapshot(conn, "bootstrap")
    fixtures = db.latest_snapshot(conn, "fixtures")
    if not boot or not fixtures:
        raise NoDataError("No data yet - run `python -m fpl.ingest` first.")
    return boot, fixtures, db.all_latest(conn, "element_summary"), db.get_meta(conn, "ready_gw", 0)

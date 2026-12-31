"""Cron-ready ingestion: bootstrap + fixtures + element summaries -> SQLite snapshots.

    python -m fpl.ingest              # bootstrap + fixtures + summaries
    python -m fpl.ingest --no-summaries
Run daily and again shortly before each deadline.
"""
from __future__ import annotations

import argparse
import logging

from . import db, livefpl, news, prices
from .client import FPLClient, FPLError

log = logging.getLogger(__name__)


def ready_gw(events: list[dict]) -> int:
    """Latest gameweek that is finished AND data_checked; per-GW analysis uses only up to
    here so half-updated numbers are never used. 0 if none."""
    done = [e["id"] for e in events if e.get("finished") and e.get("data_checked")]
    return max(done, default=0)


def relevant_players(elements: list[dict], min_minutes=1, min_selected=1.0) -> list[int]:
    return [e["id"] for e in elements
            if e.get("minutes", 0) >= min_minutes or float(e.get("selected_by_percent") or 0) >= min_selected]


def run(client: FPLClient, conn, summaries=True, force=False) -> dict:
    boot = client.bootstrap(force=force)
    prev = db.latest_snapshot(conn, "bootstrap")
    prices.record_changes(conn, prev, boot)
    news.record_changes(conn, prev, boot)
    db.put_snapshot(conn, "bootstrap", boot)
    gw = ready_gw(boot["events"])
    db.set_meta(conn, "ready_gw", gw)
    db.put_snapshot(conn, "fixtures", client.fixtures(force=force))
    fetched = failed = 0
    if summaries:
        for pid in relevant_players(boot["elements"]):
            try:
                db.put_snapshot(conn, "element_summary", client.element_summary(pid, force=force), key=pid)
                fetched += 1
            except FPLError as e:
                failed += 1
                log.warning("summary %s failed: %s", pid, e)
    result = {"ready_gw": gw, "summaries": fetched, "failed": failed}
    db.set_meta(conn, "last_ingest", result)
    log.info("ingest done: %s", result)
    return result


def run_prices(client: FPLClient, conn) -> dict:
    """Cheap refresh (one request): new bootstrap -> price-change log + current prices for every page."""
    boot = client.bootstrap(force=True)
    prev = db.latest_snapshot(conn, "bootstrap")
    changed = prices.record_changes(conn, prev, boot)
    news.record_changes(conn, prev, boot)
    db.put_snapshot(conn, "bootstrap", boot)
    db.set_meta(conn, "ready_gw", ready_gw(boot["events"]))
    result = {"price_changes": changed}
    db.set_meta(conn, "last_price_ingest", result)
    return result


def top_managers(conn) -> dict:
    """LiveFPL's top-manager figures, if today's are missing. Never lets a failed read spoil the ingest."""
    try:
        result = livefpl.refresh(db.latest_snapshot(conn, "bootstrap"))
    except Exception as e:                 # their site or page layout: tiers.py falls back to our own sample
        log.warning("LiveFPL read failed: %s", e)
        result = {"failed": str(e)}
    log.info("top managers: %s", result)
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-summaries", action="store_true")
    ap.add_argument("--prices", action="store_true", help="bootstrap only: refresh prices and log changes")
    ap.add_argument("--force", action="store_true", help="ignore cache TTL")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    conn = db.connect()
    if a.prices:
        client = FPLClient()
        print(run_prices(client, conn))
        try:
            from . import alerts
            alerts.run(conn, client)
        except Exception as e:                 # a phone alert must never break the refresh; it is tried again in half an hour
            log.warning("alerts failed: %s", type(e).__name__)
    else:
        print(run(FPLClient(), conn, summaries=not a.no_summaries, force=a.force))
    top_managers(conn)


if __name__ == "__main__":
    main()

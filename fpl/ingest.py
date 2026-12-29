"""Cron-ready ingestion: bootstrap + fixtures + element summaries -> SQLite snapshots.

    python -m fpl.ingest              # bootstrap + fixtures + summaries
    python -m fpl.ingest --no-summaries
Run daily and again shortly before each deadline.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
from datetime import datetime, timezone

from . import config, db, livefpl, news, odds, prices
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
    rebuild = news_rebuild(conn, prev, boot)
    if rebuild:
        result["rebuild"] = rebuild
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


def market_odds(conn) -> dict:
    """Betting prices from football-data.co.uk (used only when FPL_MARKET_WEIGHT > 0). odds.refresh never raises."""
    result = odds.refresh(db.latest_snapshot(conn, "bootstrap"))
    log.info("odds: %s", result)
    return result


def request_projections(conn) -> None:
    """Tell the running app there is new data: it rebuilds its saved projections when this stamp changes."""
    boot = db.latest_snapshot(conn, "bootstrap")
    if boot:                  # the flags that rebuild will see
        db.set_meta(conn, "proj_flags", flags_signature(boot))
    db.set_meta(conn, "proj_stamp", datetime.now(timezone.utc).isoformat())


def flags_signature(boot: dict) -> str:
    """Fingerprint of what projections read from the news flags (status, chance of playing). News wording is ignored."""
    flags = []
    for e in boot["elements"]:
        status, chance = e.get("status", "a"), e.get("chance_of_playing_next_round")
        flags.append((e["id"], status, 100 if chance is None and status == "a" else chance))
    return hashlib.sha1(json.dumps(sorted(flags)).encode()).hexdigest()


def news_rebuild(conn, prev: dict | None, boot: dict) -> str | None:
    """After a price refresh: request a rebuild if flags differ from what the last one saw. Returns "requested",
    "deferred" (too soon after the previous news rebuild; a later refresh picks it up) or None (nothing to do)."""
    if not config.NEWS_REBUILD:
        return None
    seen = db.get_meta(conn, "proj_flags")
    if seen is None:
        seen = flags_signature(prev or boot)
        db.set_meta(conn, "proj_flags", seen)
    if flags_signature(boot) == seen:
        return None
    now = datetime.now(timezone.utc)
    last = db.get_meta(conn, "news_rebuild_at")
    if last and (now - datetime.fromisoformat(last)).total_seconds() < config.NEWS_REBUILD_MIN_MINUTES * 60:
        log.info("news rebuild deferred: flags changed, previous news rebuild was at %s", last)
        return "deferred"
    request_projections(conn)
    db.set_meta(conn, "news_rebuild_at", now.isoformat())
    log.info("news rebuild requested: player flags changed")
    return "requested"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-summaries", action="store_true")
    ap.add_argument("--prices", action="store_true", help="bootstrap only: refresh prices and log changes")
    ap.add_argument("--force", action="store_true", help="ignore cache TTL")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    conn = db.connect()
    if a.prices:
        print(run_prices(FPLClient(), conn))
    else:
        print(run(FPLClient(), conn, summaries=not a.no_summaries, force=a.force))
        market_odds(conn)
    top_managers(conn)
    if not a.prices:          # last, so the rebuild sees everything this run fetched
        request_projections(conn)


if __name__ == "__main__":
    main()

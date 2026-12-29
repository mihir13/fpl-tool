"""News rebuild: the price refresh asks for new projections only when availability flags change, and not too often."""
import copy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest

from fpl import config, db, ingest, recommend
from fpl.app import create_app
from tests import fakedata as fd
from tests.test_all import world  # noqa: F401  (fixture)


@pytest.fixture
def feed(monkeypatch):
    """A database holding one bootstrap, and refresh(**changes to player 1) -> the price refresh's result."""
    monkeypatch.setattr(config, "NEWS_REBUILD", True)
    monkeypatch.setattr(config, "NEWS_REBUILD_MIN_MINUTES", 55.0)
    boot = fd.make_bootstrap()
    conn = db.connect(":memory:")
    db.put_snapshot(conn, "bootstrap", boot)

    def refresh(**changes):
        boot["elements"][0].update(changes)
        new = copy.deepcopy(boot)
        return ingest.run_prices(NS(bootstrap=lambda force=False: new), conn)

    return NS(conn=conn, refresh=refresh)


def stamp(conn):
    return db.get_meta(conn, "proj_stamp")


def age_last_rebuild(conn, minutes):
    db.set_meta(conn, "news_rebuild_at", (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat())


def test_no_flag_change_no_rebuild(feed):
    assert "rebuild" not in feed.refresh()
    assert "rebuild" not in feed.refresh(news="Wording only")
    assert "rebuild" not in feed.refresh(chance_of_playing_next_round=100)     # None and 100 mean the same when available
    assert stamp(feed.conn) is None


def test_flag_change_requests_one_rebuild(feed):
    assert feed.refresh(status="d", chance_of_playing_next_round=50)["rebuild"] == "requested"
    first = stamp(feed.conn)
    assert first
    assert "rebuild" not in feed.refresh()
    assert stamp(feed.conn) == first


def test_changes_inside_the_window_are_deferred_then_picked_up(feed):
    feed.refresh(status="d", chance_of_playing_next_round=75)
    first = stamp(feed.conn)
    age_last_rebuild(feed.conn, 30)
    assert feed.refresh(chance_of_playing_next_round=25)["rebuild"] == "deferred"
    assert stamp(feed.conn) == first
    age_last_rebuild(feed.conn, 60)
    assert feed.refresh()["rebuild"] == "requested"            # nothing new this time: the deferred change is not lost
    assert stamp(feed.conn) != first


def test_flag_that_flips_back_is_not_rebuilt(feed):
    feed.refresh(status="d", chance_of_playing_next_round=75)
    age_last_rebuild(feed.conn, 30)
    feed.refresh(chance_of_playing_next_round=25)
    age_last_rebuild(feed.conn, 60)
    assert "rebuild" not in feed.refresh(chance_of_playing_next_round=75)


def test_full_ingest_request_covers_earlier_flag_changes(feed):
    feed.refresh(status="d", chance_of_playing_next_round=75)
    age_last_rebuild(feed.conn, 30)
    feed.refresh(chance_of_playing_next_round=25)
    ingest.request_projections(feed.conn)                      # what the daily ingest does
    age_last_rebuild(feed.conn, 60)
    assert "rebuild" not in feed.refresh()


def test_switched_off(feed, monkeypatch):
    monkeypatch.setattr(config, "NEWS_REBUILD", False)
    assert "rebuild" not in feed.refresh(status="i", chance_of_playing_next_round=0)
    assert stamp(feed.conn) is None


def test_app_rebuilds_once_and_logs_it(world, monkeypatch, caplog):
    calls = []
    monkeypatch.setattr(recommend, "reset_projections", lambda: calls.append(1))
    monkeypatch.setattr(config, "TEAM_ID", None)
    app = create_app(conn=world["conn"], client=world["client"])
    ingest.request_projections(world["conn"])
    with caplog.at_level("INFO", logger="uvicorn.error"):
        assert app.state.check_ingest() is True
        assert app.state.check_ingest() is False
    assert len(calls) == 1
    assert caplog.text.count("projection rebuild finished") == 1

"""Automatic updates and backups: when projections are rebuilt, what a backup holds, and what tidying may drop."""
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


def test_backup_holds_plans_and_logs_and_restores(tmp_path, monkeypatch):
    import sqlite3
    from fpl import backup
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data" / "fpl.db")
    c = db.connect()
    db.set_meta(c, "state:1", {"rev": 7})
    db.put_snapshot(c, "bootstrap", {"x": 1})
    db.put_snapshot(c, "element_summary", {"big": 1}, key=5)
    (config.DATA_DIR / "study").mkdir()
    (config.DATA_DIR / "study" / "a.json").write_text("{}")
    first = datetime(2026, 12, 1, tzinfo=timezone.utc)
    files = [backup.make(tmp_path / "b", first + timedelta(days=d), keep=2) for d in range(3)]
    assert [f.exists() for f in files] == [False, True, True] and files[-1].stat().st_mode & 0o077 == 0
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "new")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "new" / "fpl.db")
    backup.restore(files[-1])
    n = db.connect()
    assert db.get_meta(n, "state:1") == {"rev": 7} and db.latest_snapshot(n, "bootstrap") == {"x": 1}
    assert db.latest_snapshot(n, "element_summary", 5) is None and (tmp_path / "new" / "study" / "a.json").exists()


def test_tidy_only_drops_copies_a_newer_one_replaces():
    from fpl import backup
    c = db.connect(":memory:")
    for name, key, day in (("element_summary", "1", "2026-11-01"), ("element_summary", "1", "2026-11-20"), ("element_summary", "2", "2026-11-01"),
                           ("bootstrap", "", "2026-11-01"), ("bootstrap", "", "2026-11-20"), ("fixtures", "", "2026-11-01"), ("fixtures", "", "2026-11-20")):
        c.execute("INSERT INTO snapshots VALUES (?,?,?,?,?)", (name, key, day, day, "{}"))
    assert backup.tidy(c, datetime(2026, 11, 21, tzinfo=timezone.utc)) == 2
    left = {tuple(r) for r in c.execute("SELECT name, key, day FROM snapshots")}
    assert ("element_summary", "2", "2026-11-01") in left and ("bootstrap", "", "2026-11-01") in left and len(left) == 5


def test_new_projections_replace_the_old_in_one_step(world, tmp_path, monkeypatch):
    """The long calculation leaves its results aside; until adopt() every page still answers from the old ones."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "connect", lambda *a: world["conn"])
    monkeypatch.setitem(recommend.PROJ, "hold", True)
    monkeypatch.setitem(recommend.PROJ, "data", {})
    monkeypatch.setitem(recommend.PROJ, "at", None)
    ingest.run(world["client"], world["conn"])
    from fpl import service
    boot, fixtures, summaries, ready = service.load_ingested(world["conn"])
    ask = lambda n: recommend.score_players(boot, fixtures, summaries, ready, 14, n)
    old, at = ask(5), recommend.projections_at()
    (tmp_path / "proj" / "stray.pkl").write_bytes(b"old")
    assert not recommend.adopt()                                         # nothing waiting: nothing changes
    assert len(recommend.project_aside()) == 2 and ask(5) is old and recommend.projections_at() == at
    assert recommend.adopt() and not list((tmp_path / "proj" / "next").iterdir()) and not (tmp_path / "proj" / "stray.pkl").exists()
    monkeypatch.setattr(recommend, "_project", lambda *a: pytest.fail("worked out again instead of read"))
    new = ask(5)
    assert new is not old and {i: s.by_gw for i, s in new.items()} == {i: s.by_gw for i, s in old.items()} and len(ask(25)) == len(old)


def test_rebuild_falls_back_when_the_side_calculation_fails(world, monkeypatch):
    from fpl.web import Web
    calls = []
    monkeypatch.setattr(config, "TEAM_ID", None)
    monkeypatch.setattr(recommend, "reset_projections", lambda: calls.append("reset"))
    monkeypatch.setattr(recommend, "adopt", lambda: calls.append("adopt") or True)
    w = Web(world["conn"], world["client"], None, real=True)
    monkeypatch.setattr(Web, "_project_aside", staticmethod(lambda: True))
    w.rebuild()
    monkeypatch.setattr(Web, "_project_aside", staticmethod(lambda: False))
    w.rebuild()
    assert calls == ["adopt", "reset"]

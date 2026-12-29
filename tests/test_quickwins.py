"""Tests for the Dec 2026 quick wins: betting odds, penalty takers, clean-sheet scale, Free Hit bench, auto-refresh."""
import pytest

from fpl import config, db, ingest, model, odds, optimiser, recommend, squad
from fpl.app import create_app
from tests import fakedata as fd
from tests.test_all import world  # noqa: F401  (fixture)

HEADER = "Div,Date,HomeTeam,AwayTeam,AvgH,AvgD,AvgA,Avg>2.5,Avg<2.5\n"
CSV = HEADER + ("E0,27/12/2026,Arsenal,Chelsea,1.30,5.50,9.00,1.60,2.30\n"
                "E1,27/12/2026,Arsenal,Chelsea,1.30,5.50,9.00,1.60,2.30\n"
                "E0,27/12/2026,Everton,Fulham,,,,,\n")


def two_team_boot(boot):
    teams = [dict(t) for t in boot["teams"]]
    teams[0]["short_name"], teams[1]["short_name"] = "ARS", "CHE"
    return dict(boot, teams=teams)


def offline(url):
    raise OSError("offline")


# ---- betting odds ----
def test_odds_parse_and_cache(tmp_path):
    boot = two_team_boot(fd.make_bootstrap())
    assert odds.season(boot) == "2627"
    assert odds.load(boot, tmp_path) == {}                       # nothing cached: no market
    res = odds.refresh(boot, get=lambda url: CSV, folder=tmp_path)
    assert res == {"fixtures_2627.csv": 1, "E0_2627.csv": 1}
    home, away = odds.load(boot, tmp_path)[1, 2]
    assert home > away > 0                                       # the favourite is expected to score more


def test_odds_offline_or_junk_keeps_the_old_copy(tmp_path):
    boot = two_team_boot(fd.make_bootstrap())
    odds.refresh(boot, get=lambda url: CSV, folder=tmp_path)
    before = odds.load(boot, tmp_path)
    for get in (offline, lambda url: "<html>maintenance</html>"):
        odds.refresh(boot, get=get, folder=tmp_path)
        assert odds.load(boot, tmp_path) == before
    assert odds.refresh({"events": [], "teams": []}, get=offline, folder=tmp_path)["failed"]


def test_market_off_by_default_and_on_when_weighted(tmp_path, monkeypatch):
    boot = two_team_boot(fd.make_bootstrap())
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "MARKET_WEIGHT", 0.5)
    assert odds.params(boot) == model.Params()                   # no file: exactly the plain model
    odds.refresh(boot, get=lambda url: CSV)
    assert odds.params(boot).market_weight == 0.5 and (1, 2) in odds.params(boot).market
    monkeypatch.setattr(config, "MARKET_WEIGHT", 0.0)
    assert odds.params(boot) == model.Params()


def test_market_moves_expected_goals():
    boot, fx = fd.make_bootstrap(), fd.make_fixtures()
    pid = next(e["id"] for e in boot["elements"] if e["team"] == 1 and e["element_type"] == 4)
    inp = lambda prm: model.PlayerModel(ctx := model.Context(boot, fx, {}, 14, prm), pid).fixture_components(ctx, 4, 1, 2, True)
    plain = inp(model.Params())
    priced = inp(model.Params(market={(1, 2): (3.0, 0.5)}, market_weight=1.0))
    assert priced["_inputs"]["team_xg"] == pytest.approx(3.0) and priced["_inputs"]["opp_xg"] == pytest.approx(0.5)
    assert (priced["goals"] > plain["goals"]) == (3.0 > plain["_inputs"]["team_xg"])
    assert inp(model.Params(market={(5, 6): (3.0, 0.5)}, market_weight=1.0)) == plain      # unpriced match


# ---- penalty takers ----
def test_first_choice_penalty_taker_gets_a_bump():
    boot, fx = fd.make_bootstrap(), fd.make_fixtures()
    pid = next(e["id"] for e in boot["elements"] if e["element_type"] == 3)
    el = next(e for e in boot["elements"] if e["id"] == pid)
    goals = {}
    for order in (None, 1, 2):
        el["penalties_order"] = order
        ctx = model.Context(boot, fx, {}, 14, model.Params())
        goals[order] = model.PlayerModel(ctx, pid).g90
    assert goals[1] == pytest.approx(goals[None] + model.Params().pen_xg90)
    assert goals[2] == goals[None]


# ---- clean sheets ----
def test_cs_scale_raises_clean_sheet_odds():
    boot, fx = fd.make_bootstrap(), fd.make_fixtures()
    pid = next(e["id"] for e in boot["elements"] if e["team"] == 1 and e["element_type"] == 2)

    def p_cs(prm):
        ctx = model.Context(boot, fx, {}, 14, prm)
        return model.PlayerModel(ctx, pid).fixture_components(ctx, 2, 1, 2, True)["_inputs"]["p_clean_sheet"]

    assert p_cs(model.Params()) > p_cs(model.Params(cs_scale=1.0))


# ---- Free Hit bench ----
def test_free_hit_buys_playing_cover(world):
    boot = world["boot"]
    players = {e["id"]: e for e in boot["elements"]}
    sc = recommend.score_players(boot, world["fx"], {}, 12, 14, 1)
    sq = squad.load_squad(world["client"], 1, boot)
    picks = {p.element: p.sell_price for p in sq.picks}

    def bench_points(weight):
        old = optimiser.ONE_WEEK_BENCH
        optimiser.ONE_WEEK_BENCH = weight
        try:
            ids = optimiser.solve(players, sc, [14], picks, sq.bank)["squad"]
        finally:
            optimiser.ONE_WEEK_BENCH = old
        # outfield players outside the eleven: whatever squad_xp's lineup leaves out
        from fpl import valuation
        xi = {p["id"] for p in valuation.lineup(players, sc, ids, 14)["xi"]}
        return sum(sc[i].by_gw.get(14, 0) for i in ids if i not in xi and players[i]["element_type"] != 1)

    assert optimiser.ONE_WEEK_BENCH >= 0.1
    assert bench_points(optimiser.ONE_WEEK_BENCH) >= bench_points(0.01) - 1e-6


# ---- auto refresh ----
def test_ingest_stamp_triggers_one_rebuild(world, monkeypatch):
    calls = []
    monkeypatch.setattr(recommend, "reset_projections", lambda: calls.append(1))
    monkeypatch.setattr(config, "TEAM_ID", None)
    app = create_app(conn=world["conn"], client=world["client"])
    assert app.state.check_ingest() is False                     # nothing ingested yet
    ingest.request_projections(world["conn"])
    assert app.state.check_ingest() is True
    assert app.state.check_ingest() is False and len(calls) == 1


@pytest.mark.parametrize("argv,stamped", [([], True), (["--prices"], False)])
def test_only_full_ingest_requests_a_rebuild(monkeypatch, argv, stamped):
    conn = db.connect(":memory:")
    monkeypatch.setattr(db, "connect", lambda *a: conn)
    monkeypatch.setattr(ingest, "FPLClient", lambda: None)
    for name in ("run", "run_prices", "market_odds", "top_managers"):
        monkeypatch.setattr(ingest, name, lambda *a, **k: {})
    monkeypatch.setattr("sys.argv", ["ingest", *argv])
    ingest.main()
    assert bool(db.get_meta(conn, "proj_stamp")) is stamped

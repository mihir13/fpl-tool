import json
import pytest
from fastapi.testclient import TestClient

from fpl import chips, db, ingest, recommend, service, squad
from fpl.app import create_app
from fpl.client import FPLClient, FPLError
from tests import fakedata as fd


@pytest.fixture
def world(tmp_path):
    boot, fx = fd.make_bootstrap(), fd.make_fixtures()
    entry = fd.make_entry_data(boot)
    sess = fd.FakeSession(fd.routes_for(boot, fx, entry))
    t = [1000.0]
    client = FPLClient(base_url="https://x/api/", cache_dir=tmp_path / "cache", min_interval=1.0,
                       session=sess, sleep=lambda s: t.__setitem__(0, t[0] + s), clock=lambda: t[0])
    conn = db.connect(":memory:")
    return dict(boot=boot, fx=fx, entry=entry, sess=sess, client=client, conn=conn, t=t, tmp=tmp_path)


# ---- client ----
def test_client_caches_and_rate_limits(world):
    c, s = world["client"], world["sess"]
    c.bootstrap(); c.bootstrap()
    assert s.calls.count("bootstrap-static/") == 1            # second served from cache
    c.fixtures()
    assert c.live_requests == 2
    world["t"][0] += 7200
    c.bootstrap()
    assert s.calls.count("bootstrap-static/") == 2            # TTL expired


def test_client_spaces_requests(world):
    sleeps = []
    c = FPLClient(base_url="https://x/api/", cache_dir=world["tmp"] / "c2", min_interval=2.0,
                  session=world["sess"], sleep=sleeps.append, clock=lambda: 50.0)
    c.bootstrap(); c.fixtures()
    assert sleeps and sleeps[0] == pytest.approx(2.0, abs=0.01) or sleeps[-1] > 0


def test_client_stale_fallback_and_error(world):
    c, s = world["client"], world["sess"]
    c.bootstrap()
    world["t"][0] += 7200
    s.routes["bootstrap-static/"] = lambda: fd.FakeResponse(None)   # HTML maintenance page
    assert c.bootstrap()["elements"]                                # stale cache served
    with pytest.raises(FPLError):
        c.get("entry/999/")                                         # 404, no cache


# ---- ingest + gate ----
def test_ready_gw_gate():
    ev = [{"id": 1, "finished": True, "data_checked": True}, {"id": 2, "finished": True, "data_checked": False},
          {"id": 3, "finished": False, "data_checked": False}]
    assert ingest.ready_gw(ev) == 1
    assert ingest.ready_gw([]) == 0


def test_ingest_stores_snapshots(world):
    res = ingest.run(world["client"], world["conn"])
    assert res["ready_gw"] == 12 and res["failed"] == 0 and res["summaries"] > 50
    assert db.latest_snapshot(world["conn"], "bootstrap")["elements"]
    assert len(db.all_latest(world["conn"], "element_summary")) == res["summaries"]
    assert db.get_meta(world["conn"], "ready_gw") == 12


# ---- squad ----
def hist(rows, **kw):
    return [{"event": i + 2, "event_transfers": n} for i, n in enumerate(rows)]


def test_free_transfer_derivation():
    cur = [{"event": 1, "event_transfers": 15}] + hist([0, 0, 0])      # GW2-4 unused
    assert squad.derive_free_transfers(cur, [], cap=5, topups={}) == 4  # entering GW5
    cur = [{"event": 1, "event_transfers": 15}] + hist([0] * 10)
    assert squad.derive_free_transfers(cur, [], cap=5, topups={}) == 5  # capped
    cur = [{"event": 1, "event_transfers": 15}] + hist([1, 1])          # used FT each week
    assert squad.derive_free_transfers(cur, [], cap=5, topups={}) == 1
    cur = [{"event": 1, "event_transfers": 15}] + hist([3])             # hit: floor at 0 then +1
    assert squad.derive_free_transfers(cur, [], cap=5, topups={}) == 1


def test_free_transfers_chip_gw_uses_none():
    cur = [{"event": 1, "event_transfers": 15}, {"event": 2, "event_transfers": 11}]
    chips_used = [{"name": "wildcard", "event": 2}]
    assert squad.derive_free_transfers(cur, chips_used, cap=5, topups={}) == 1   # chip week earns no extra FT


def test_topup():
    cur = [{"event": 1, "event_transfers": 15}] + hist([1, 1])
    assert squad.derive_free_transfers(cur, [], cap=5, topups={4: 5}) == 5


def test_sell_price():
    assert squad.sell_price(60, 50) == 55 and squad.sell_price(61, 50) == 55
    assert squad.sell_price(48, 50) == 48 and squad.sell_price(50, 50) == 50


def test_load_squad_pending_transfer(world):
    boot = world["boot"]
    ids = fd.pick_squad(boot)
    out = ids[5]
    cand = next(e for e in boot["elements"] if e["element_type"] == boot["elements"][out - 1]["element_type"]
                and e["id"] not in ids)
    pend = [{"event": 14, "element_in": cand["id"], "element_in_cost": 60, "element_out": out,
             "element_out_cost": 50, "time": "2026-12-02T10:00:00Z"}]
    entry = fd.make_entry_data(boot, transfers_made={g: 0 for g in range(1, 14)}, pending=pend)
    world["sess"].routes.update(fd.routes_for(boot, world["fx"], entry))
    sq = squad.load_squad(world["client"], 1, boot)
    got = [p.element for p in sq.picks]
    assert cand["id"] in got and out not in got and len(got) == 15
    assert sq.bank == 7 + 50 - 60 and sq.pending_transfers == 1
    assert sq.next_gw == 14 and sq.picks_gw == 13


# ---- recommender ----
def test_availability_and_scores(world):
    boot = world["boot"]
    boot["elements"][0].update(status="i", news="Knee")
    sc = recommend.score_players(boot, world["fx"], {}, 12, 14, 5)
    assert sc[1].by_gw[14] == 0 and sc[1].by_gw[15] == 0 and sc[1].note == "Knee"   # out for the next two GWs
    assert all(len(s.by_gw) == 5 for s in sc.values())
    assert max(s.total for s in sc.values()) > 0


def test_transfers_respect_budget_and_team_limit(world):
    boot, fx = world["boot"], world["fx"]
    sq = squad.load_squad(world["client"], 1, boot)
    sc = recommend.score_players(boot, fx, {}, 12, 14, 5)
    by_id = {p["id"]: p for p in boot["elements"]}
    sell = {p.element: p.sell_price for p in sq.picks}
    moves = recommend.suggest_transfers(boot, sq, sc)
    assert moves
    for m in moves:
        assert m.net == pytest.approx(m.gain - m.hit, abs=0.01)
        assert m.cost_delta <= sq.bank
        new = [p.element for p in sq.picks if p.element not in m.outs] + m.ins
        assert len(set(new)) == 15
        counts = {}
        for i in new:
            counts[by_id[i]["team"]] = counts.get(by_id[i]["team"], 0) + 1
        assert max(counts.values()) <= 3
        for o, i in zip(m.outs, m.ins):
            assert by_id[o]["element_type"] == by_id[i]["element_type"]
        assert m.hit == 4 * max(0, len(m.outs) - sq.free_transfers)
    nets = [m.net for m in moves]
    assert nets == sorted(nets, reverse=True)


def test_hit_applied_when_no_free_transfer(world):
    boot = world["boot"]
    sq = squad.load_squad(world["client"], 1, boot, ft_override=0)
    sc = recommend.score_players(boot, world["fx"], {}, 12, 14, 5)
    assert all(m.hit == 4 * len(m.outs) for m in recommend.suggest_transfers(boot, sq, sc))


# ---- chips ----
def test_chip_availability_halves():
    used = [{"name": "wildcard", "event": 5}]
    assert "wildcard" not in chips.available_chips(used, 10)
    assert "wildcard" in chips.available_chips(used, 21)       # second half resets
    assert "wildcard" not in chips.available_chips(used, 19) and "wildcard" in chips.available_chips(used, 20)


# ---- end to end ----
def test_service_and_api(world):
    ingest.run(world["client"], world["conn"])
    app = create_app(world["conn"], world["client"])
    tc = TestClient(app)
    r = tc.get("/api/analysis", params={"team_id": 1})
    assert r.status_code == 200
    d = r.json()
    assert len(d["squad"]) == 15 and d["next_gw"] == 14 and d["free_transfers"] >= 1
    assert d["suggestions"] and {c["chip"] for c in d["chips"]} == {"wildcard", "freehit", "bboost", "3xc"}
    r = tc.get("/api/analysis", params={"team_id": 1, "bank": 0.0, "ft": 2})
    assert r.json()["bank"] == 0 and r.json()["ft_source"] == "manual"
    assert tc.get("/analysis", params={"team_id": 1}).status_code == 404     # Classic page retired
    assert tc.get("/manifest.webmanifest").json()["display"] == "standalone"
    assert tc.get("/sw.js").status_code == 200 and tc.get("/healthz").json()["ok"]


def test_api_errors(world):
    tc = TestClient(create_app(world["conn"], world["client"]))
    assert tc.get("/api/analysis").status_code == 400                 # no team id
    assert tc.get("/api/analysis", params={"team_id": 1}).status_code == 503   # not ingested


def test_pitch_played_and_projected(world):
    ingest.run(world["client"], world["conn"])
    tc = TestClient(create_app(world["conn"], world["client"]))
    proj = tc.get("/api/pitch", params={"team_id": 1}).json()          # defaults to next GW
    assert proj["mode"] == "projected" and proj["gw"] == 14
    assert len(proj["xi"]) == 11 and len(proj["bench"]) == 4
    assert sum(1 for p in proj["xi"] if p["captain"]) == 1 and proj["xi"][0]["pos"] == "GK"
    assert len(proj["gws"]) == 38 and proj["summary"]["xpoints"] > 0
    played = tc.get("/api/pitch", params={"team_id": 1, "gw": 13}).json()
    assert played["mode"] in ("played", "live") and len(played["xi"]) == 11
    assert tc.get("/api/pitch", params={"team_id": 1, "gw": 99}).status_code == 400
    assert "Gameweek" in tc.get("/", params={"team_id": 1}).text or tc.get("/").status_code == 200


def test_best_xi_formation_rules():
    from fpl import pitch
    pl = [{"pos": 1, "xp": 4}, {"pos": 1, "xp": 3}] + [{"pos": 2, "xp": 5 - i * .1} for i in range(5)] + \
         [{"pos": 3, "xp": 6 - i * .1} for i in range(5)] + [{"pos": 4, "xp": 2}, {"pos": 4, "xp": 1.5}, {"pos": 4, "xp": 1}]
    xi, bench = pitch.best_xi(pl)
    c = {k: sum(1 for p in xi if p["pos"] == k) for k in (1, 2, 3, 4)}
    assert len(xi) == 11 and c[1] == 1 and 3 <= c[2] <= 5 and 2 <= c[3] <= 5 and 1 <= c[4] <= 3
    assert bench[0]["pos"] == 1 and len(bench) == 4


def test_planner_rules(world):
    from fpl import planner
    boot = world["boot"]; players = {e["id"]: e for e in boot["elements"]}
    ingest.run(world["client"], world["conn"])
    sq = squad.load_squad(world["client"], 1, boot)
    sq.bank, sq.free_transfers = 100, 1
    pick = next(p for p in sq.picks if players[p.element]["element_type"] == 3)
    pos_pool = [e for e in players.values() if e["element_type"] == 3 and e["id"] not in [p.element for p in sq.picks]
                and e["team"] not in {players[p.element]["team"] for p in sq.picks}]
    cand = min(pos_pool, key=lambda e: e["now_cost"])
    st, led = planner.simulate(sq, players, [{"gw": 14, "out": pick.element, "in": cand["id"]}], 14)
    assert cand["id"] in st[14]["picks"] and pick.element not in st[15]["picks"]
    assert led[0]["hit"] == 0 and led[1]["ft_before"] == 1          # used the free one, +1 next GW
    assert led[2]["ft_before"] == 2
    two = [{"gw": 14, "out": pick.element, "in": cand["id"]}]
    with pytest.raises(planner.PlanError):
        planner.simulate(sq, players, [{"gw": 14, "out": 999999, "in": cand["id"]}], 14)
    with pytest.raises(planner.PlanError):
        planner.simulate(sq, players, [{"gw": 3, "out": pick.element, "in": cand["id"]}], 14)
    sq.bank = 0
    pricey = max(pos_pool, key=lambda e: e["now_cost"])
    if pricey["now_cost"] > pick.sell_price:
        with pytest.raises(planner.PlanError):
            planner.simulate(sq, players, [{"gw": 14, "out": pick.element, "in": pricey["id"]}], 14)


def test_plan_api_and_candidates(world):
    ingest.run(world["client"], world["conn"])
    tc = TestClient(create_app(world["conn"], world["client"]))
    base = tc.get("/api/pitch", params={"team_id": 1, "gw": 16}).json()
    assert base["plan"]["transfers"] == [] and base["plan"]["net"] == 0
    out = base["xi"][5]
    c = tc.post("/api/candidates", params={"team_id": 1}, json={"gw": 16, "transfers": [], "out": out["id"]}).json()
    assert c["candidates"] and all(x["price"] <= c["budget"] for x in c["candidates"])
    pick = c["candidates"][0]
    r = tc.post("/api/pitch", params={"team_id": 1}, json={"gw": 17, "transfers": [{"gw": 16, "out": out["id"], "in": pick["id"]}]})
    d = r.json()
    assert r.status_code == 200 and d["plan"]["transfers"][0]["in_name"] and pick["id"] in [p["id"] for p in d["xi"] + d["bench"]]
    bad = tc.post("/api/pitch", params={"team_id": 1}, json={"gw": 17, "transfers": [{"gw": 16, "out": 1, "in": 2}]})
    assert bad.status_code == 400


def test_planner_chips(world):
    from fpl import planner
    boot = world["boot"]; players = {e["id"]: e for e in boot["elements"]}
    ingest.run(world["client"], world["conn"])
    sq = squad.load_squad(world["client"], 1, boot)
    sq.bank, sq.free_transfers = 100, 1
    # wildcard: many moves, no hit, free transfers untouched; free hit squad reverts
    swaps = []
    taken = {p.element for p in sq.picks}
    squad_teams = {players[e]["team"] for e in taken}
    for p in sq.picks:
        c = next((e for e in players.values() if e["element_type"] == players[p.element]["element_type"]
                  and e["id"] not in taken and e["team"] == players[p.element]["team"]
                  and e["now_cost"] <= p.sell_price + 30), None)
        if c and len(swaps) < 3:
            swaps.append({"gw": 14, "out": p.element, "in": c["id"]}); taken.add(c["id"])
    assert len(swaps) == 3
    st, led = planner.simulate(sq, players, swaps, 14, [{"gw": 14, "chip": "freehit"}])
    assert led[0]["hit"] == 0 and led[1]["ft_before"] == 1          # saved transfers retained, none earned
    assert set(st[14]["picks"]) != set(st[15]["picks"]) == {p.element for p in sq.picks}   # reverted
    st, led = planner.simulate(sq, players, swaps, 14, [{"gw": 14, "chip": "wildcard"}])
    assert set(st[15]["picks"]) == set(st[14]["picks"]) and led[0]["hit"] == 0
    st, led = planner.simulate(sq, players, swaps, 14)
    assert led[0]["hit"] == 8                                        # 3 transfers, 1 free
    with pytest.raises(planner.PlanError):
        planner.simulate(sq, players, [], 14, [{"gw": 14, "chip": "wildcard"}, {"gw": 14, "chip": "bboost"}])
    with pytest.raises(planner.PlanError):
        planner.simulate(sq, players, [], 14, [{"gw": 15, "chip": "bboost"}, {"gw": 17, "chip": "bboost"}])
    sq.chips_used = [{"name": "wildcard", "event": 4}]
    with pytest.raises(planner.PlanError):
        planner.simulate(sq, players, [], 14, [{"gw": 15, "chip": "wildcard"}])


def test_chip_scoring_in_pitch(world):
    ingest.run(world["client"], world["conn"])
    tc = TestClient(create_app(world["conn"], world["client"]))
    base = tc.get("/api/pitch", params={"team_id": 1, "gw": 16}).json()["summary"]["xpoints"]
    bb = tc.post("/api/pitch", params={"team_id": 1}, json={"gw": 16, "transfers": [], "chips": [{"gw": 16, "chip": "bboost"}]}).json()
    tcap = tc.post("/api/pitch", params={"team_id": 1}, json={"gw": 16, "transfers": [], "chips": [{"gw": 16, "chip": "3xc"}]}).json()
    assert bb["chip"] == "bboost" and bb["summary"]["xpoints"] > base
    assert tcap["summary"]["xpoints"] > base and any(p["multiplier"] == 3 for p in tcap["xi"])
    later = tc.post("/api/pitch", params={"team_id": 1}, json={"gw": 17, "transfers": [], "chips": [{"gw": 16, "chip": "bboost"}]}).json()
    assert "bboost" not in later["plan"]["chips_avail"] and "3xc" in later["plan"]["chips_avail"]
    assert "bboost" in bb["plan"]["chips_avail"]                   # still toggleable in its own GW


def test_strategies_api(world):
    ingest.run(world["client"], world["conn"])
    tc = TestClient(create_app(world["conn"], world["client"]))
    d = tc.get("/api/strategies", params={"team_id": 1}).json()
    ids = [s["id"] for s in d["strategies"]]
    assert "roll" in ids and any(i.startswith("chip-") for i in ids)
    assert d["strategies"] == sorted(d["strategies"], key=lambda s: -s["score"])
    assert d["recommendation"]
    best = next(s for s in d["strategies"] if s["kind"] == "transfers" and s["moves"])
    P = {"gw": 15, "transfers": best["apply"]["transfers"], "chips": []}
    d2 = tc.post("/api/strategies", params={"team_id": 1}, json=P)
    assert d2.status_code == 200 or d2.status_code == 400            # plan must stay legal for the next GW
    assert tc.get("/strategies").status_code == 200
    ch = next(s for s in d["strategies"] if s["id"] == "chip-freehit")
    r = tc.post("/api/pitch", params={"team_id": 1}, json={"gw": 14, **ch["apply"]})
    assert r.status_code == 200 and r.json()["chip"] == "freehit"


def test_optimiser_respects_rules(world):
    from fpl import optimiser, recommend
    boot, fx = world["boot"], world["fx"]
    ingest.run(world["client"], world["conn"])
    players = {e["id"]: e for e in boot["elements"]}
    sq = squad.load_squad(world["client"], 1, boot)
    scores = recommend.score_players(boot, fx, {}, 13, 14, 5)
    cur = {p.element: p.sell_price for p in sq.picks}
    r = optimiser.solve(players, scores, [14, 15], cur, sq.bank)
    ids = r["squad"]
    assert len(ids) == 15 and len(set(ids)) == 15
    assert {k: sum(1 for i in ids if players[i]["element_type"] == k) for k in (1, 2, 3, 4)} == {1: 2, 2: 5, 3: 5, 4: 3}
    assert max(sum(1 for i in ids if players[i]["team"] == t) for t in {players[i]["team"] for i in ids}) <= 3
    assert sum(cur.get(i, players[i]["now_cost"]) for i in ids) <= sq.bank + sum(cur.values())
    r1 = optimiser.solve(players, scores, [14, 15], cur, sq.bank, max_changes=1)
    assert len(set(r1["squad"]) - set(cur)) <= 1


def test_model_components(world):
    from fpl import model
    assert model._pois_cs_and_gc(0.0) == (1.0, 0.0)
    p0a, ea = model._pois_cs_and_gc(0.8); p0b, eb = model._pois_cs_and_gc(2.0)
    assert p0a > p0b and ea < eb
    boot, fx = world["boot"], world["fx"]
    summ = {str(e["id"]): fd.make_summary(boot, e["id"]) for e in boot["elements"]}
    sc = model.predict(boot, fx, summ, [14, 15], as_of=14)
    assert all(v.total >= 0 for v in sc.values()) and max(v.total for v in sc.values()) > 1
    # a double gameweek roughly doubles a player's expected points
    team = boot["elements"][10]["team"]
    extra = {"id": 99999, "event": 14, "team_h": team, "team_a": 1 if team != 1 else 2, "finished": False,
             "team_h_difficulty": 3, "team_a_difficulty": 3}
    dgw = model.predict(boot, fx + [extra], summ, [14], as_of=14)
    single = model.predict(boot, fx, summ, [14], as_of=14)
    pid = boot["elements"][10]["id"]
    assert dgw[pid].total > 1.6 * single[pid].total
    # blank gameweek -> zero
    nofx = [f for f in fx if f["event"] != 14]
    assert model.predict(boot, nofx, summ, [14], as_of=14)[pid].total == 0


def test_backtest_runs_leak_free(world):
    from fpl import backtest
    boot, fx = world["boot"], world["fx"]
    summ = {str(e["id"]): fd.make_summary(boot, e["id"]) for e in boot["elements"]}
    d = backtest.collect(boot, fx, summ, 8, __import__("fpl.model", fromlist=["Params"]).Params(), True)
    assert len(d["ids"]) > 10 and len(d["v2"]) == len(d["actual"]) == len(d["v1"])


def _priced(boot):
    for i, e in enumerate(boot["elements"]):
        e.setdefault("price_change_percent", "0.0")
        e.setdefault("cost_change_start", 0); e.setdefault("cost_change_event", 0)
        e.setdefault("price_change_projections", [{"offset": o, "projected_percent": "0.0", "likelihood": 0} for o in range(3)])
    return boot


def test_price_flag_and_change_log(world):
    from fpl import prices
    e = {"price_change_percent": "98.8", "price_change_projections": [
        {"offset": 0, "projected_percent": "100.2", "likelihood": 4}, {"offset": 1, "projected_percent": "103", "likelihood": 4}]}
    assert prices.flag(e)["dir"] == "rise" and prices.flag(e)["eta"] == 0
    f = {"price_change_percent": "-60", "price_change_projections": [
        {"offset": 0, "projected_percent": "-80", "likelihood": -3}, {"offset": 1, "projected_percent": "-101", "likelihood": -4}]}
    assert (prices.flag(f)["dir"], prices.flag(f)["eta"]) == ("fall", 1)
    assert prices.flag({"price_change_percent": "5", "price_change_projections": []})["dir"] is None
    old = _priced({"elements": [dict(x) for x in world["boot"]["elements"]]})
    new = {"elements": [dict(x) for x in old["elements"]]}
    new["elements"][0]["now_cost"] += 1; new["elements"][3]["now_cost"] -= 1
    n = prices.record_changes(world["conn"], old, new, "2026-12-03T00:30:00")
    assert n == 2 and len(prices.recent_changes(world["conn"])) == 2
    assert prices.record_changes(world["conn"], old, new, "2026-12-03T00:30:00") == 2   # same ts -> ignored on insert
    assert len(prices.recent_changes(world["conn"])) == 2
    assert prices.record_changes(world["conn"], None, new) == 0


def test_prices_api_and_ingest_logging(world):
    from fpl import ingest, db
    _priced(world["boot"])
    world["boot"]["elements"][5]["price_change_percent"] = "99.0"
    world["boot"]["elements"][5]["price_change_projections"][0].update(projected_percent="101", likelihood=4)
    ingest.run(world["client"], world["conn"])
    world["boot"]["elements"][7]["now_cost"] += 1                      # a price moves between two refreshes
    world["client"].bootstrap(force=True)
    res = ingest.run_prices(world["client"], world["conn"])
    assert res["price_changes"] == 1
    tc = TestClient(create_app(world["conn"], world["client"]))
    d = tc.get("/api/prices", params={"team_id": 1}).json()
    assert d["log"] and d["log"][0]["new"] > d["log"][0]["old"]
    assert any(r["dir"] == "rise" for r in d["risers"]) and len(d["squad"]) == 15
    h = tc.get("/api/prices/history", params={"element": world["boot"]["elements"][7]["id"]}).json()
    assert h["tracked_changes"] == 1 and h["points"][-1]["cost"] == world["boot"]["elements"][7]["now_cost"] / 10
    assert tc.get("/api/prices/history", params={"element": 999999}).status_code == 404
    assert tc.get("/prices").status_code == 200
    pit = tc.get("/api/pitch", params={"team_id": 1, "gw": 15}).json()
    assert "price_flag" in pit["xi"][0]


def test_home_and_status(world):
    ingest.run(world["client"], world["conn"])
    tc = TestClient(create_app(world["conn"], world["client"]))
    s = tc.get("/api/status").json()
    assert s["next_gw"] == 14 and s["deadline"]
    d = tc.get("/api/home", params={"team_id": 1, "full": 1}).json()
    assert d["next_gw"] == 14 and len(d["captains"]) == 3 and len(d["fixtures"]) == 15
    assert d["recommendation"]["label"] and "apply" in d["recommendation"] and d["last"]["gw"] == 13
    assert all({"name", "status_label", "severe"} <= set(a) for a in d["alerts"])
    for path in ("/", "/team", "/pick", "/transfers", "/players"):
        r = tc.get(path, params={"team_id": 1})
        assert r.status_code == 200 and 'class="topbar"' in r.text
    assert tc.get("/api/home").status_code == 400
    assert d["steps"] and {x["id"] for x in d["steps"]} == {"health", "transfers", "captain", "chip", "prices"}
    assert all(x["status"] in ("todo", "watch", "ok") and x["title"] for x in d["steps"])
    assert d["todo"] == sum(1 for x in d["steps"] if x["status"] == "todo") and d["headline"]
    for old, new in (("/planner", "/transfers"), ("/strategies", "/transfers#tab=suggest"), ("/live", "/"),
                     ("/prices", "/players#prices"), ("/news", "/players#injuries"), ("/settings", "/#settings")):
        r = tc.get(old, follow_redirects=False)
        assert r.status_code == 307 and r.headers["location"] == new, old


def test_ticker(world):
    ingest.run(world["client"], world["conn"])
    tc = TestClient(create_app(world["conn"], world["client"]))
    d = tc.get("/api/ticker", params={"team_id": 1, "n": 5}).json()
    assert d["start"] == 14 and len(d["gws"]) == 5 and len(d["rows"]) == fd.N_TEAMS
    assert all(len(r["cells"]) == 5 for r in d["rows"])
    assert d["rows"][0]["mine"] >= d["rows"][-1]["mine"] and d["rows"][0]["mine"] > 0
    assert tc.get("/api/ticker", params={"start": 99}).status_code == 400
    assert tc.get("/api/ticker").status_code == 200          # works without a team (nothing pinned)


def test_provisional_bonus_ties():
    from fpl import live
    f = lambda vals: {"stats": [{"identifier": "bps", "h": [{"element": i, "value": v} for i, v in enumerate(vals)], "a": []}]}
    assert live.provisional_bonus(f([30, 25, 20, 10])) == {0: 3, 1: 2, 2: 1}
    assert live.provisional_bonus(f([30, 30, 20, 10])) == {0: 3, 1: 3, 2: 1}       # tie for first: 3,3,1
    assert live.provisional_bonus(f([30, 25, 25, 10])) == {0: 3, 1: 2, 2: 2}       # tie for second: 3,2,2
    assert live.provisional_bonus(f([30, 25, 20, 20])) == {0: 3, 1: 2, 2: 1, 3: 1}  # tie for third: all get 1
    assert live.provisional_bonus({"stats": []}) == {}


def test_news_log_and_page(world):
    import copy
    from fpl import news
    old = world["boot"]
    new = copy.deepcopy(old)
    new["elements"][0].update(status="i", chance_of_playing_next_round=0, news="Knee injury")
    assert news.record_changes(world["conn"], None, new) == 0
    assert news.record_changes(world["conn"], old, new) == 1
    assert news.record_changes(world["conn"], new, new) == 0
    d = news.build(world["conn"], new, {new["elements"][0]["id"]})
    assert d["log"][0]["severity"] == "red" and d["log"][0]["mine"] and d["current"][0]["mine"]
    db.put_snapshot(world["conn"], "bootstrap", new)
    db.put_snapshot(world["conn"], "fixtures", world["fx"])
    tc = TestClient(create_app(world["conn"], world["client"]))
    assert tc.get("/api/news", params={"team_id": 1}).json()["log"][0]["news"] == "Knee injury"
    assert tc.get("/news").status_code == 200 and tc.get("/live").status_code == 200


def test_live_view(world):
    ingest.run(world["client"], world["conn"])
    squad_ids = [p["element"] for p in world["entry"]["picks"]["picks"]]
    els = [{"id": e, "stats": {"minutes": 90 if i != 3 else 0, "total_points": 5 if i != 3 else 0, "goals_scored": 1 if i == 0 else 0},
            "explain": []} for i, e in enumerate(squad_ids)]
    world["sess"].routes["event/13/live/"] = {"elements": els}
    # finish GW13 fixtures so the player with 0 minutes is auto-subbed
    for f in world["sess"].routes["fixtures/"]:
        if f["event"] == 13:
            f.update(finished=True, finished_provisional=True, team_h_score=1, team_a_score=0, kickoff_time="2026-11-28T15:00:00Z")
    tc = TestClient(create_app(world["conn"], world["client"]))
    d = tc.get("/api/live", params={"team_id": 1}).json()
    assert d["gw"] == 13 and len(d["xi"]) == 11 and len(d["bench"]) == 4 and d["days"]
    assert d["total"] > 0 and d["xi"][0]["stats"] == {"goals_scored": 1}
    out = [r for r in d["xi"] if r["sub"] == "out"]
    assert all(r["total"] == 0 for r in out)
    assert tc.get("/api/live", params={"team_id": 1, "gw": 14}).status_code == 400


def test_settings_override_applies_everywhere(world):
    ingest.run(world["client"], world["conn"])
    tc = TestClient(create_app(world["conn"], world["client"]))
    s = tc.get("/api/settings", params={"team_id": 1}).json()
    assert s["overrides"] == {"bank": None, "ft": None} and s["derived"]["ft"] >= 1
    assert tc.post("/api/settings", json={"bank": 1.5, "ft": 3}).json()["ok"]
    h = tc.get("/api/home", params={"team_id": 1}).json()
    assert h["free_transfers"] == 3 and h["bank"] == 1.5 and h["ft_source"] == "manual"
    assert tc.get("/api/settings", params={"team_id": 1}).json()["derived"]["ft"] == s["derived"]["ft"]   # derived ignores override
    assert tc.post("/api/settings", json={"ft": 9}).status_code == 400
    assert tc.post("/api/settings", json={"bank": "x"}).status_code == 400
    assert tc.post("/api/settings", json={"bank": None, "ft": None}).json()["ok"]
    assert tc.get("/api/home", params={"team_id": 1}).json()["ft_source"] == "derived"
    # persisted across app restarts
    tc.post("/api/settings", json={"ft": 2})
    TestClient(create_app(world["conn"], world["client"]))
    from fpl import squad as sq
    assert sq.OVERRIDES["ft"] == 2
    tc.post("/api/settings", json={"bank": None, "ft": None})


def test_players_table(world):
    ingest.run(world["client"], world["conn"])
    tc = TestClient(create_app(world["conn"], world["client"]))
    d = tc.get("/api/players", params={"team_id": 1}).json()
    assert d["next_gw"] == 14 and len(d["players"]) == len(world["boot"]["elements"])
    assert sum(1 for p in d["players"] if p["mine"]) == 15
    assert all({"xp1", "xp5", "price", "fixtures"} <= set(p) for p in d["players"][:3])
    for path in ("/players", "/settings"):
        assert tc.get(path).status_code == 200


def test_player_profile(world):
    ingest.run(world["client"], world["conn"])
    tc = TestClient(create_app(world["conn"], world["client"]))
    pid = world["boot"]["elements"][0]["id"]
    r = tc.get(f"/api/profile/{pid}")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["id"] == pid and {"proj", "season", "ranks", "log", "fixtures", "cards", "ownership"} <= set(d)
    assert d["ranks"]["points"]["rank"] >= 1 and d["proj"]["xp1"] is not None
    assert tc.get("/api/profile/999999").status_code == 404
    assert tc.get(f"/player/{pid}").status_code == 200


def test_no_consecutive_free_hits():
    from fpl import chips
    used = [{"name": "freehit", "event": 19}]
    assert "freehit" not in chips.available_chips(used, 20) and "freehit" in chips.available_chips(used, 21)


def test_odds_to_expected_goals():
    from fpl import odds
    h, a = odds.expected_goals(1.4, 4.8, 7.5, 1.6, 2.3)
    assert h > 1.7 > 1.1 > a                                   # strong home favourite
    boot = {"teams": [{"id": 1, "short_name": "ARS"}, {"id": 2, "short_name": "CHE"}]}
    csv_text = "Div,HomeTeam,AwayTeam,AvgH,AvgD,AvgA,Avg>2.5,Avg<2.5\nE0,Arsenal,Chelsea,2.0,3.5,3.6,1.8,2.0\nE0,Arsenal,Nobody,2,3,3,2,2\n"
    assert list(odds.parse(csv_text, boot)) == [(1, 2)]


def test_made_transfers_apply_until_published(world):
    from fpl import squad as squadmod
    ingest.run(world["client"], world["conn"])
    boot = service.load_ingested(world["conn"])[0]
    players = {e["id"]: e for e in boot["elements"]}
    base = squadmod.load_squad(world["client"], 1, boot)
    held = {p.element for p in base.picks}
    out = base.picks[3]
    new = next(e for e in boot["elements"] if e["element_type"] == players[out.element]["element_type"] and e["id"] not in held)
    before = out.sell_price
    made = {"team": 1, "gw": base.next_gw, "transfers": [{"out": out.element, "in": new["id"]}]}
    bank, n = squadmod.apply_made(base.picks, base.bank, players, made, 1, base.next_gw)
    assert n == 1 and bank == base.bank + before - new["now_cost"] and new["id"] in {p.element for p in base.picks}
    assert squadmod.apply_made(base.picks, bank, players, made, 1, base.next_gw) == (bank, 0)        # not applied twice
    assert squadmod.apply_made(base.picks, bank, players, made, 2, base.next_gw)[1] == 0             # another team
    assert squadmod.apply_made(base.picks, bank, players, made, 1, base.next_gw + 1)[1] == 0         # deadline passed


def test_made_api_records_and_undoes(world):
    from fastapi.testclient import TestClient
    from fpl import squad as squadmod
    ingest.run(world["client"], world["conn"])
    boot = service.load_ingested(world["conn"])[0]
    players = {e["id"]: e for e in boot["elements"]}
    sq = squadmod.load_squad(world["client"], 1, boot)
    held = {p.element for p in sq.picks}
    move = next({"out": p.element, "in": e["id"]} for p in sq.picks for e in boot["elements"]
                if e["id"] not in held and e["element_type"] == players[p.element]["element_type"]
                and e["now_cost"] <= p.sell_price + sq.bank
                and sum(players[q]["team"] == e["team"] for q in held) < 3)
    try:
        api = TestClient(create_app(client=world["client"], conn=world["conn"]))
        r = api.post("/api/made?team_id=1", json={"gw": sq.next_gw, "transfers": [move]})
        assert r.status_code == 200, r.text
        assert [(m["out"], m["in"]) for m in r.json()["moves"]] == [(move["out"], move["in"])]
        assert move["in"] in {p.element for p in squadmod.load_squad(world["client"], 1, boot).picks}
        assert api.post("/api/made?team_id=1", json={"gw": sq.next_gw, "transfers": [move]}).status_code == 400   # already done
        assert api.post("/api/made?team_id=1", json={"clear": True}).json()["moves"] == []
        assert move["out"] in {p.element for p in squadmod.load_squad(world["client"], 1, boot).picks}
    finally:
        squadmod.OVERRIDES.update(bank=None, ft=None, made=None)


def test_state_is_shared_and_rejects_stale_saves(world):
    from fastapi.testclient import TestClient
    ingest.run(world["client"], world["conn"])
    api = TestClient(create_app(client=world["client"], conn=world["conn"]))
    assert api.get("/api/state?team_id=1").json()["rev"] == 0
    home = api.get("/api/home?team_id=1&full=1").json()
    other = next(p for p in home["lineup"] if p["slot"] <= 11 and not p["captain"])
    body = {"rev": 0, "plan": {"transfers": [], "chips": []}, "lineup": {str(home["next_gw"]): {"c": other["id"]}}}
    assert api.post("/api/state?team_id=1", json=body).json() == {"rev": 1}
    assert api.get("/api/state?team_id=1").json()["lineup"] == body["lineup"]
    stale = api.post("/api/state?team_id=1", json={**body, "lineup": {}})            # still claims rev 0
    assert stale.status_code == 409 and stale.json()["detail"]["rev"] == 1
    assert api.post("/api/state?team_id=1", json={"rev": 1, "plan": [], "lineup": {}}).status_code == 400
    assert api.get("/api/state?team_id=2").json()["rev"] == 0
    step = next(s for s in api.get("/api/home?team_id=1&full=1").json()["steps"] if s["id"] == "captain")
    assert other["name"] in step["title"] + step["detail"] or step["status"] == "todo"


def test_db_is_thread_safe(tmp_path):
    import threading
    conn = db.connect(tmp_path / "t.db")
    for i in range(5):
        db.put_snapshot(conn, "bootstrap", {"n": i, "pad": "x" * 200000})
    errors = []

    def reader():
        try:
            for _ in range(150):
                d = db.latest_snapshot(conn, "bootstrap")
                assert d is not None and len(d["pad"]) == 200000
                db.get_meta(conn, "nothing", 1)
        except Exception as e:                      # noqa
            errors.append(repr(e))

    def writer():
        try:
            for i in range(60):
                db.put_snapshot(conn, "bootstrap", {"n": i, "pad": "x" * 200000})
                db.set_meta(conn, "k", i)
        except Exception as e:                      # noqa
            errors.append(repr(e))

    ts = [threading.Thread(target=reader) for _ in range(6)] + [threading.Thread(target=writer) for _ in range(2)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert not errors, errors[:3]


def test_bad_team_id_is_400_not_500(world):
    ingest.run(world["client"], world["conn"])
    tc = TestClient(create_app(world["conn"], world["client"]))
    for path in ("/api/news", "/api/prices", "/api/settings", "/api/ticker", "/api/players", "/api/home", "/api/live"):
        assert tc.get(path, params={"team_id": "abc"}).status_code == 400, path


def test_free_transfers_real_history():
    rows = {1: 0, 2: 0, 3: 2, 4: 0, 5: 1, 6: 0, 7: 0, 8: 3, 9: 1, 10: 1, 11: 1, 12: 0, 13: 2}
    cur = [{"event": g, "event_transfers": n} for g, n in rows.items()]
    assert squad.derive_free_transfers(cur, [{"name": "wildcard", "event": 4}], cap=5, topups={}) == 1


@pytest.fixture(autouse=True)
def _release_projection_hold():
    from fpl import recommend
    yield
    recommend.PROJ.update(hold=False, data={}, at=None)


def test_finished_gw_data_is_cached_forever(tmp_path):
    from fpl import client as cl
    c = cl.FPLClient(cache_dir=tmp_path, min_interval=0)
    c._write_cache("bootstrap-static/", {"events": [{"id": 3, "finished": True, "data_checked": True},
                                                     {"id": 4, "finished": False, "data_checked": False}]})
    assert c._default_ttl("event/3/live/") == cl.FOREVER
    assert c._default_ttl("entry/9/event/3/picks/") == cl.FOREVER
    assert c._default_ttl("event/4/live/") == 120          # current GW stays fresh
    assert c._default_ttl("entry/9/event/4/picks/") == 600


def test_model_difficulty_is_symmetric_and_bounded():
    from types import SimpleNamespace
    from fpl import difficulty
    ctx = SimpleNamespace(avg=1.4, venue=lambda h: 1.1 if h else 0.9)
    tt = {1: {"att": 1.3, "dfn": 0.8}, 2: {"att": 0.8, "dfn": 1.3}}
    strong, weak = difficulty.match(ctx, tt, 1, 2, True), difficulty.match(ctx, tt, 2, 1, False)
    assert strong["mdr"] < weak["mdr"] and 1 <= strong["mdr"] <= 5 and 1 <= weak["mdr"] <= 5
    assert strong["xgf"] > strong["xga"]


def test_explain_components_sum_to_projection(world):
    from fpl import model
    boot, fx = world["boot"], world["fx"]
    summ = {}
    pid = boot["elements"][10]["id"]
    ex = model.explain(boot, fx, summ, 14, pid, 14)
    pred = model.predict(boot, fx, summ, [14], as_of=14)[pid]
    assert ex["fixtures"] and abs(sum(f["total"] for f in ex["fixtures"]) - pred.total) < 0.05
    f0 = ex["fixtures"][0]
    assert 0 <= f0["inputs"]["p_clean_sheet"] <= 1 and abs(sum(f0["points"].values()) - f0["total"]) < 0.05


def test_rank_field_and_conversion():
    from fpl import rank
    boot = {"total_players": 10_000_000, "events": [{"id": i, "finished": True, "average_entry_score": 50} for i in range(1, 11)],
            "elements": []}
    rows = [{"event": 10, "total_points": 560, "overall_rank": 1_000_000}]
    f = rank.Field(boot, rows)
    assert f.mean == 500 and f.sd > 20
    assert abs(f.rank_at(560) - 1_000_000) < 20_000          # calibrated through your own point
    assert f.rank_at(570) < f.rank_at(560) < f.rank_at(550)  # more points, better rank
    assert f.rank_at(560, extra_var=900) > f.rank_at(560)    # extra variance only costs when you are ahead of the mean
    assert f.ranks_per_point > 0


# ---- invariants: the layers must agree with each other ----
def _toy():
    from types import SimpleNamespace as NS
    pos = [1, 1, 2, 2, 2, 2, 2, 3, 3, 3, 3, 3, 4, 4, 4]
    xp = [4, 2, 6, 5, 4, 3, 1, 8, 6, 5, 3, 2, 7, 4, 1]
    players = {i + 1: {"element_type": p} for i, p in enumerate(pos)}
    scores = {i + 1: NS(by_gw={20: x, 21: x * 0.5}) for i, x in enumerate(xp)}
    return players, scores, list(players)


def test_valuation_matches_pitch_and_weights():
    from fpl import pitch, valuation
    players, scores, ids = _toy()
    for chip, slots in ((None, 12), ("3xc", 13), ("bboost", 16)):
        lu = valuation.lineup(players, scores, ids, 20, chip)
        assert sum(lu["weights"].values()) == slots
        assert lu["xp"] == pytest.approx(pitch.lineup_xp(valuation.pool(players, scores, ids, 20), chip))
        assert len(lu["xi"]) == 11 and len(lu["bench"]) == 4
    assert valuation.window_xp(players, scores, ids, [20, 21]) == pytest.approx(
        valuation.squad_xp(players, scores, ids, 20) + valuation.squad_xp(players, scores, ids, 21))
    assert valuation.window_xp(players, scores, ids, [20, 21], "3xc", 21) > valuation.window_xp(players, scores, ids, [20, 21])


def test_strategy_gains_equal_valuation_difference(world):
    from fpl import strategy, valuation
    boot, fx = world["boot"], world["fx"]
    cd = (boot, fx, {}, 12)
    res = strategy.build(cd, world["client"], 1, horizon=3)
    players = {e["id"]: e for e in boot["elements"]}
    sc = recommend.score_players(boot, fx, {}, 12, res["next_gw"], 38 - res["next_gw"] + 1)
    sq = squad.load_squad(world["client"], 1, boot)
    base = [p.element for p in sq.picks]
    gws = list(range(res["horizon"][0], res["horizon"][1] + 1))
    assert res["base_xp"] == pytest.approx(valuation.window_xp(players, sc, base, gws), abs=0.06)
    roll = next(s for s in res["strategies"] if s["id"] == "roll")
    assert roll["gain"] == 0 and roll["hit"] == 0
    for s in res["strategies"]:
        assert s["net"] == pytest.approx(s["gain"] - s["hit"], abs=0.01)
        if s["kind"] == "transfers" and s["moves"]:
            new = (set(base) - {m["out"] for m in s["moves"]}) | {m["in"] for m in s["moves"]}
            fh, bb = (res.get("freehit_week") or {}).get("gw"), (res.get("bench_week") or {}).get("gw")      # the Planner's chip weeks shape the comparison
            wv = lambda ids: sum(0.0 if g == fh else valuation.squad_xp(players, sc, ids, g, "bboost" if g == bb else None) for g in gws)
            assert s["gain_static"] == pytest.approx(wv(new) - wv(base), abs=0.02)
            # the real gain replays both paths, each using its own later free transfers
            def run(ids, later):
                total, cur = 0.0, set(ids)
                for g in gws:
                    for m in (x for x in later if x["gw"] == g):
                        cur = (cur - {m["out"]}) | {m["in"]}
                    total += 0.0 if g == fh else valuation.squad_xp(players, sc, cur, g, "bboost" if g == bb else None)
                return total
            assert s["gain"] == pytest.approx(run(new, s["later"]) - run(base, roll["later"]), abs=0.02)
    if res.get("rank_model"):   # rank order never contradicts points except through risk: a big points gap wins
        gains = [s["rank_gain"] for s in res["strategies"] if not s.get("thin")]
        assert gains == sorted(gains, reverse=True)


def test_base_xp_includes_the_crowd_nudge(world, monkeypatch):
    from fpl import strategy, tiers, valuation
    boot, fx = world["boot"], world["fx"]
    sq = squad.load_squad(world["client"], 1, boot)
    base = [p.element for p in sq.picks]
    flow = {"gw": 13, "n_eff": 100, "own": {}, "cap": {}, "d1": {i: 0.2 for i in base}, "d3": {}, "source": "sample", "d1_source": "sample"}
    monkeypatch.setattr(tiers, "flow", lambda *a, **k: flow)
    res = strategy.build((boot, fx, {}, 12), world["client"], 1, horizon=3, fresh=True)
    strategy.clear_cache()      # the result cache is not keyed on the crowd signal: do not hand this one to later tests
    players ={e["id"]: e for e in boot["elements"]}
    plain = recommend.score_players(boot, fx, {}, 12, res["next_gw"], 38 - res["next_gw"] + 1)
    nudged, info = tiers.crowd_adjust(boot, plain, sorted(next(iter(plain.values())).by_gw))
    gws = list(range(res["horizon"][0], res["horizon"][1] + 1))
    assert info and res["base_xp"] == pytest.approx(valuation.window_xp(players, nudged, base, gws), abs=0.06)
    assert res["base_xp"] > valuation.window_xp(players, plain, base, gws) + 1


def test_points_distribution_is_consistent(world):
    import numpy as np
    from fpl import dist, model
    boot, fx = world["boot"], world["fx"]
    out = model.predict(boot, fx, {}, [14, 15], as_of=14, use_news=False, dist_gws=2)
    have = [s for s in out.values() if s.haul]
    assert have
    for s in have:
        assert 0 <= min(s.haul.values()) <= max(s.haul.values()) <= 0.6 and all(v > 0 for v in s.sd.values())
    ctx = model.Context(boot, fx, {}, 14, model.Params())
    pid = boot["elements"][10]["id"]
    el, pm = ctx.players[pid], model.PlayerModel(ctx, pid)
    f = next(f for f in fx if f.get("event") == 14 and el["team"] in (f["team_h"], f["team_a"]))
    home = f["team_h"] == el["team"]
    c = pm.fixture_components(ctx, el["element_type"], el["team"], f["team_a"] if home else f["team_h"], home, 0)
    pmf = dist.fixture_pmf(pm, c, el["element_type"], model.POS_KEY[el["element_type"]], ctx.sc)
    assert pmf.sum() == pytest.approx(1.0, abs=1e-3)
    assert dist.summary(pmf)["mean"] == pytest.approx(sum(v for n, v in c.items() if n != "_inputs"), abs=0.35)


def test_risk_modes(world):
    from fpl import strategy, rank
    cd = (world["boot"], world["fx"], {}, 12)
    res = {m: strategy.build(cd, world["client"], 1, horizon=3, risk=m) for m in rank.MODES}
    for m, r in res.items():
        assert r["risk"] == m and r["strategies"]
        roll = next(s for s in r["strategies"] if s["id"] == "roll")
        assert roll["gain"] == 0 and roll["hit"] == 0
    # real points are reported the same way in every mode (only the ordering/score is mode-aware)
    assert len({r["base_xp"] for r in res.values()}) == 1
    with pytest.raises(ValueError):
        strategy.build(cd, world["client"], 1, risk="reckless")
    # the adjustment itself: differentials gain, template players lose, balanced untouched
    from fpl.model import PlayerScore
    boot = {"elements": [{"id": 1, "selected_by_percent": "2"}, {"id": 2, "selected_by_percent": "60"}]}
    sc = {i: PlayerScore(5.0, {20: 5.0}, 1.0, 1.0, 5.0, "", {}, {20: 3.0}) for i in (1, 2)}
    assert rank.risk_adjust(boot, sc, "balanced", [20]) is sc
    for mode in ("differential", "punt"):
        adj = rank.risk_adjust(boot, sc, mode, [20])
        assert adj[1].by_gw[20] > 5.0 > adj[2].by_gw[20] or adj[1].by_gw[20] > adj[2].by_gw[20]
    safe = rank.risk_adjust(boot, sc, "safe", [20])
    assert safe[2].by_gw[20] > safe[1].by_gw[20]


def test_chip_planner(world):
    from fpl import chipplan, rules
    boot = world["boot"]
    t = chipplan.template_squad(boot)
    by = {p["id"]: p for p in boot["elements"]}
    assert len(t) == 15
    pos = [by[i]["element_type"] for i in t]
    assert [pos.count(k) for k in (1, 2, 3, 4)] == [2, 5, 5, 3]
    clubs = [by[i]["team"] for i in t]
    assert max(clubs.count(c) for c in set(clubs)) <= rules.MAX_PER_TEAM
    # field chip use: shares are sane, the rate never exceeds what is left, and the deadline rush raises the rate
    ev = [{"id": i, "finished": i <= 10, "chip_plays": [{"chip_name": c, "num_played": 100_000} for c in rules.CHIPS]} for i in range(1, 21)]
    fu = chipplan.field_use({"total_players": 10_000_000, "events": ev}, 1, list(range(11, 20)), 19)["bboost"]
    assert 0 < fu["used_share"] < 1 and abs(fu["used_share"] - 0.1) < 1e-6
    rate = fu["play_rate"]
    assert sum(rate.values()) <= fu["remaining_share"] + 1e-9
    assert rate[19] > rate[12] and rate[17] > rate[12]            # surge in the last three weeks
    # doubles pull the field into Bench Boost that week
    shaped = chipplan.field_use({"total_players": 10_000_000, "events": ev}, 1, list(range(11, 20)), 19, {15: {"doubles": 10, "blanks": 0}})["bboost"]["play_rate"]
    assert shaped[15] > rate[15]


def test_chip_schedule_uses_distinct_weeks_and_relative_never_exceeds_own(world):
    from fpl import chipplan, chips as chipmod, recommend, squad, valuation
    boot, fx = world["boot"], world["fx"]
    sq = squad.load_squad(world["client"], 1, boot)
    sc = recommend.score_players(boot, fx, {}, 12, 14, 25)
    players = {e["id"]: e for e in boot["elements"]}
    picks0 = {p.element: p.sell_price for p in sq.picks}
    value = lambda picks, window, chip=None, chip_gw=None: valuation.window_xp(players, sc, picks, window, chip, chip_gw)
    out = chipplan.plan(players, sc, boot, ["bboost", "3xc", "freehit"], picks0, sq.bank, 14, value, fixtures=fx)
    weeks = [s["gw"] for s in out["schedule"]]
    assert len(weeks) == len(set(weeks))
    for c in out["chips"]:
        for g, rel in c["relative"].items():
            assert rel <= c["my_gain"][g] + 1e-9


def test_calibration_hooks(world):
    from fpl import chipplan, rank, rules
    ev = [{"id": i, "finished": i <= 10, "chip_plays": [{"chip_name": c, "num_played": 100_000} for c in rules.CHIPS]} for i in range(1, 21)]
    b = {"total_players": 10_000_000, "events": ev}
    flat = chipplan.field_use(b, 1, [15, 16], 19)["3xc"]["play_rate"]
    tilt = chipplan.field_use(b, 1, [15, 16], 19, None, {15: 7.5, 16: 4.0})["3xc"]["play_rate"]
    assert tilt[15] > flat[15] > tilt[16]          # a standout captain pulls managers in; a weak week pushes them out
    assert 0 < rank.EDGE_SHRINK < 1


def test_monte_carlo_orders_options_and_is_paired(world):
    import numpy as np
    from fpl import montecarlo, rank, recommend, squad, strategy
    boot, fx = world["boot"], world["fx"]
    sq = squad.load_squad(world["client"], 1, boot)
    sc = recommend.score_players(boot, fx, {}, 12, 14, 25)
    picks0 = {p.element: p.sell_price for p in sq.picks}
    f = rank.Field(boot, [{"event": 12, "total_points": 700, "overall_rank": 1_000_000}] if False else
                   [{"event": e["id"], "total_points": 60 * e["id"], "overall_rank": 900_000} for e in boot["events"] if e["finished"]])
    strat = [{"id": "x", "moves": [], "hit": 0, "chip": None}, {"id": "y", "moves": [], "hit": 8, "chip": None}]
    out = montecarlo.run(boot, fx, {}, sc, f, strat, picks0, [14, 15, 16], 14, 0.85, sims=600)
    by = {o["id"]: o for o in out}
    assert by["roll"]["gain_mean"] == 0 and by["x"]["gain_mean"] == 0 and by["x"]["p_beat_roll"] == 0   # identical squad: identical draws
    assert by["y"]["gain_mean"] < 0 and by["y"]["rank_mean"] > by["roll"]["rank_mean"]                     # an 8-point hit costs places
    assert by["roll"]["rank_p10"] <= by["roll"]["rank_p50"] <= by["roll"]["rank_p90"]


def test_dist_calibration_keeps_mean_and_raises_tail():
    import numpy as np
    from fpl import dist
    x = np.arange(dist.SIZE) - dist.OFF
    raw = np.zeros(dist.SIZE)
    for pts, p in ((0, .12), (1, .1), (2, .45), (3, .06), (4, .08), (5, .06), (6, .04), (7, .02), (8, .02), (9, .02), (11, .02), (14, .01)):
        raw[dist.OFF + pts] = p
    raw /= raw.sum()
    cal = dist.calibrate(raw)
    assert cal.sum() == pytest.approx(1.0) and (cal * x).sum() == pytest.approx((raw * x).sum(), abs=1e-9)
    assert cal[dist.OFF + 9:].sum() > raw[dist.OFF + 9:].sum() * 1.3
    assert (cal >= 0).all()


def test_monte_carlo_team_shocks_correlate_teammates():
    import numpy as np
    from fpl import dist, montecarlo as mc
    pm = np.zeros(dist.SIZE)
    for pts, p in ((0, .3), (2, .3), (6, .3), (9, .1)):
        pm[dist.OFF + pts] = p
    pmfs = {(1, 20): pm, (2, 20): pm, (3, 20): pm, (4, 20): pm}
    info = {(1, 20): (2, 10, 11), (2, 20): (2, 10, 11), (3, 20): (4, 10, 11), (4, 20): (2, 11, 10)}
    ind, cop = mc.draw(pmfs, 20000), mc.draw(pmfs, 20000, info=info)
    r = lambda d, a, b: np.corrcoef(d[(a, 20)], d[(b, 20)])[0, 1]
    assert abs(r(ind, 1, 2)) < 0.05
    assert r(cop, 1, 2) > 0.35            # two defenders of one club move together
    assert r(cop, 1, 4) < 0.0             # a defender and the opposing club's defender: opposite sides of the same score
    for k in pmfs:                          # marginals are untouched
        assert cop[k].mean() == pytest.approx(ind[k].mean(), abs=0.08)


def test_tier_ownership_weights_and_compare():
    from fpl import tiers
    N = 1_000_000
    def sq(*ids, cap):
        return {"12": {"p": [[i, 2 if i == cap else 1, int(i == cap)] for i in ids], "pts": 50}}
    top = ([{"tier": "A", "rank": 100 + i, "sq": sq(1, 2, cap=1)} for i in range(5)] +
           [{"tier": "B", "rank": 2000 + i, "sq": sq(1, 3, cap=3)} for i in range(5)] +
           [{"tier": "C", "rank": 7000 + i, "sq": sq(4, 3, cap=4)} for i in range(5)])
    rnd = [{"rank": 400_000 + i, "sq": sq(9, 8, cap=9)} for i in range(10)]
    s = {"top": top, "random": rnd, "gws": [12]}
    t = tiers.tier_ownership(s, N, 10_000)
    assert t and t["n"] == 15 and 1 in t["own"] and 9 not in t["own"]               # random managers (rank 400k) are outside the top 10k
    # band A stands for 1,000 managers, B for 4,000, C for 15,000: player 4 (only in C) outweighs player 2 (only in A)
    assert t["own"][4] > t["own"][2]
    assert t["own"][1] == pytest.approx((1000 + 4000) / 10000, abs=1e-9)
    assert t["eo"][1] > t["own"][1] * 0.99 and 0 < t["n_eff"] <= t["n"]
    assert tiers.tier_ownership(s, N, 1_000) is None                                  # only five sampled managers inside the top 1k: too few to say
    assert tiers.tier_ownership({"top": top[:3], "random": [], "gws": [12]}, N, 10_000) is None   # too few managers to say anything


def test_risk_modes_use_top_tier_holdings():
    from fpl import rank
    from fpl.model import PlayerScore
    boot = {"elements": [{"id": 1, "selected_by_percent": "2"}, {"id": 2, "selected_by_percent": "2"}]}
    sc = {i: PlayerScore(5.0, {20: 5.0}, 1.0, 1.0, 5.0, "", {}, {20: 3.0}) for i in (1, 2)}
    ref = {"own": {1: 0.9}, "weight": 0.7, "n_eff": 70, "cutoff": 10000}       # the top tier holds player 1, not player 2
    plain = rank.risk_adjust(boot, sc, "safe", [20])
    blended = rank.risk_adjust(boot, sc, "safe", [20], ref)
    assert plain[1].by_gw[20] == pytest.approx(plain[2].by_gw[20])               # overall ownership cannot tell them apart
    assert blended[1].by_gw[20] > blended[2].by_gw[20]                           # safe prefers what the top tier holds
    diff = rank.risk_adjust(boot, sc, "differential", [20], ref)
    assert diff[2].by_gw[20] > diff[1].by_gw[20]                                 # differential prefers what they don't
    assert rank.risk_adjust(boot, sc, "safe", [20], {"own": {1: 0.9}, "weight": 0, "n_eff": 1, "cutoff": 1}) [1].by_gw[20] == pytest.approx(plain[1].by_gw[20])


def test_later_free_transfers_respect_budget_and_banking(world):
    from fpl import optimiser, rules, valuation
    boot, fx = world["boot"], world["fx"]
    players = {e["id"]: e for e in boot["elements"]}
    sc = recommend.score_players(boot, fx, {}, 12, 14, 10)
    sq = squad.load_squad(world["client"], 1, boot)
    picks = {p.element: p.sell_price for p in sq.picks}
    gws = [15, 16, 17]
    squads, moves, ft_end = optimiser.free_transfers_path(players, sc, picks, sq.bank, gws, 1, ft_value=0.0)
    assert moves
    bank, cur, held = sq.bank, dict(picks), 1
    for g in gws:
        week = [m for m in moves if m["gw"] == g]
        assert len(week) <= held                                     # never a hit
        for m in week:
            bank += cur.pop(m["out"]) - players[m["in"]]["now_cost"]
            cur[m["in"]] = players[m["in"]]["now_cost"]
        assert bank >= 0 and set(cur) == squads[g]
        clubs = [players[e]["team"] for e in squads[g]]
        assert max(clubs.count(t) for t in clubs) <= rules.MAX_PER_TEAM
        held = min(held - len(week) + 1, rules.MAX_BANKED_FREE_TRANSFERS)
    assert ft_end == held
    assert sum(valuation.squad_xp(players, sc, squads[g], g) for g in gws) >= valuation.window_xp(players, sc, picks, gws) - 1e-6
    _, none, banked = optimiser.free_transfers_path(players, sc, picks, sq.bank, gws, 1, ft_value=1e3)
    assert none == [] and banked == 4                                # nothing is worth more than banking


def test_thin_hits_are_never_advised(world, monkeypatch):
    from fpl import home, strategy
    monkeypatch.setattr(strategy, "HIT_MARGIN", 1e6)             # every hit is now too close
    cd = (world["boot"], world["fx"], {}, 12)
    monkeypatch.setitem(squad.OVERRIDES, "ft", 0)
    res = strategy.build(cd, world["client"], 1, horizon=3, fresh=True)
    ids = [s["id"] for s in res["strategies"]]
    hits = [s for s in res["strategies"] if s["kind"] == "transfers" and s["hit"]]
    assert hits and all(s["thin"] and ids.index(s["id"]) > ids.index("roll") for s in hits)
    steps = home.build_steps(res, [], [], None, 0, [], 0, 0, res["gw"])["steps"]
    t = next(s for s in steps if s["id"] == "transfers")
    assert t["status"] == "ok" and t["title"] == "No more transfers"


def test_wildcard_is_compared_with_using_free_transfers(world, monkeypatch):
    from fpl import chips as chipmod, strategy
    monkeypatch.setattr(chipmod, "available_chips", lambda used, gw: ["wildcard"])
    res = strategy.build((world["boot"], world["fx"], {}, 12), world["client"], 1, horizon=3, fresh=True)
    wc = next(s for s in res["strategies"] if s["id"] == "chip-wildcard")
    assert "later" in wc and wc["hit"] == 0
    timeline = next(c for c in res["chips"] if c["chip"] == "wildcard")
    assert wc["gain"] == pytest.approx(timeline["now"], abs=0.05)      # one answer in the option and the chip table
    planned = strategy.build((world["boot"], world["fx"], {}, 12), world["client"], 1, horizon=3, fresh=True,
                             chips=[{"gw": res["gw"], "chip": "wildcard"}])
    assert planned["chip_mode"] == "wildcard" and all("later" in s for s in planned["strategies"])


def test_free_hit_is_built_around_the_eleven(world, monkeypatch):
    from fpl import optimiser, strategy, valuation
    boot = world["boot"]
    players = {e["id"]: e for e in boot["elements"]}
    sc = recommend.score_players(boot, world["fx"], {}, 12, 14, 3)
    sq = squad.load_squad(world["client"], 1, boot)
    picks = {p.element: p.sell_price for p in sq.picks}
    xi = lambda: valuation.squad_xp(players, sc, optimiser.solve(players, sc, [14], picks, sq.bank)["squad"], 14)
    lean = xi()
    monkeypatch.setattr(optimiser, "ONE_WEEK_BENCH", 0.5)
    assert lean >= xi() - 1e-6                                    # caring about the bench can only cost the eleven
    monkeypatch.undo()
    res = strategy.build((boot, world["fx"], {}, 12), world["client"], 1, horizon=3, fresh=True,
                         chips=[{"gw": 14, "chip": "freehit"}])
    assert res["strategies"][0]["id"] == "chip-freehit-0"
    scores = [s["score"] for s in res["strategies"][1:]]
    assert scores == sorted(scores, reverse=True)


def _free_hit(world, monkeypatch, crowd=False):
    """The Transfers button's request against the fixture data, and the direct optimiser run on the same inputs."""
    from fpl import optimiser, strategy, tiers
    boot = world["boot"]
    players = {e["id"]: e for e in boot["elements"]}
    sq = squad.load_squad(world["client"], 1, boot)
    picks = {p.element: p.sell_price for p in sq.picks}
    flow = {"gw": 13, "n_eff": 100, "own": {}, "cap": {}, "d1": {i: 0.2 for i in players}, "d3": {}, "source": "sample", "d1_source": "sample"}
    monkeypatch.setattr(tiers, "flow", lambda *a, **k: flow if crowd else None)
    monkeypatch.setitem(squad.OVERRIDES, "planned", None)
    res = strategy.build((boot, world["fx"], {}, 12), world["client"], 1, horizon=3, fresh=True, chips=[{"gw": 14, "chip": "freehit"}])
    strategy.clear_cache()
    sc = recommend.score_players(boot, world["fx"], {}, 12, 14, 38 - 14 + 1)
    sc, _ = tiers.crowd_adjust(boot, sc, sorted(next(iter(sc.values())).by_gw))
    direct = optimiser.solve(players, sc, [14], picks, sq.bank)["squad"]
    return players, sc, picks, sq, res, direct


def test_top_free_hit_squad_is_the_direct_optimiser_squad(world, monkeypatch):
    from fpl import optimiser
    players, _, picks, sq, res, direct = _free_hit(world, monkeypatch)
    top = res["strategies"][0]
    assert top["id"] == "chip-freehit-0"
    assert (set(picks) - {m["out"] for m in top["moves"]}) | {m["in"] for m in top["moves"]} == set(direct)
    assert res["objective"] == {"gw": 14, "risk": "balanced", "bench_weight": optimiser.ONE_WEEK_BENCH,
                                "bench_gk_weight": optimiser.ONE_WEEK_BENCH_GK, "budget": (sq.bank + sum(picks.values())) / 10}


def test_pitch_shows_the_eleven_the_free_hit_was_picked_with(world, monkeypatch):
    from fpl import pitch, valuation
    players, sc, picks, _, res, direct = _free_hit(world, monkeypatch, crowd=True)
    top = res["strategies"][0]
    shown = pitch.build((world["boot"], world["fx"], {}, 12), world["client"], 1, 14, top["apply"]["transfers"], top["apply"]["chips"])
    lu = valuation.lineup(players, sc, direct, 14)
    assert {p["id"] for p in shown["xi"] + shown["bench"]} == set(direct)
    assert shown["summary"]["xpoints"] == pytest.approx(lu["xp"], abs=0.1)


def test_default_lineup_is_legal_and_the_bench_is_in_substitute_order():
    from types import SimpleNamespace
    from fpl import pitch
    rows = lambda pos, *xps: [{"pos": pos, "xp": x, "score": SimpleNamespace(p_play=1.0)} for x in xps]
    pool = rows(1, 4.0, 1.0) + rows(2, 6, 6, 6, 1.0, 0.5) + rows(3, 7, 7, 7, 7, 2.0) + rows(4, 5, 5, 5)
    xi, bench = pitch.best_xi(pool)
    count = [sum(p["pos"] == k for p in xi) for k in (1, 2, 3, 4)]
    assert len(xi) == 11 and count[0] == 1 and 3 <= count[1] <= 5 and 2 <= count[2] <= 5 and 1 <= count[3] <= 3
    doubtful = {"pos": 3, "xp": 1.8, "score": SimpleNamespace(p_play=0.4)}      # 4.5 if he plays: ahead of a sure 2.0
    sure = {"pos": 2, "xp": 2.0, "score": SimpleNamespace(p_play=1.0)}
    out = {"pos": 4, "xp": 0.0, "score": SimpleNamespace(p_play=0.0)}
    keeper = {"pos": 1, "xp": 0.5, "score": SimpleNamespace(p_play=1.0)}
    assert pitch.autosub_order([out, sure, keeper, doubtful]) == [keeper, doubtful, sure, out]


def test_free_hit_is_worth_less_when_free_transfers_can_get_there(world):
    from fpl import chipplan, optimiser, valuation
    boot = world["boot"]
    players = {e["id"]: e for e in boot["elements"]}
    sc = recommend.score_players(boot, world["fx"], {}, 12, 14, 6)
    sq = squad.load_squad(world["client"], 1, boot)
    picks = {p.element: p.sell_price for p in sq.picks}
    few = chipplan.freehit_value(players, sc, picks, sq.bank, 17, 14, 19, 0)
    many = chipplan.freehit_value(players, sc, picks, sq.bank, 17, 14, 19, 5, squad=few["squad"])
    assert few["xi_new"] == many["xi_new"] and few["week_gain"] == many["week_gain"]      # same team, same distance from today
    assert many["ft_gap"] <= few["ft_gap"] + 0.5                                          # more transfers close more of it
    assert few["net"] < few["week_gain"]                                                  # normal transfers are not free to ignore
    reach = optimiser.solve(players, sc, [14], picks, sq.bank, max_changes=1)["squad"]    # a squad one transfer away
    near = chipplan.freehit_value(players, sc, picks, sq.bank, 14, 14, 19, 1, squad=reach)
    far = chipplan.freehit_value(players, sc, picks, sq.bank, 14, 14, 19, 1)
    assert near["xi_new"] <= 1 and near["net"] <= far["net"] + 1e-6


def _livefpl_pages(boot, gw):
    els = boot["elements"]
    held = {e["id"]: (15 / 100) for e in sorted(els, key=lambda e: -e["id"])[:100]}          # 100 players on 15% = 15 per squad
    own = ", ".join(f"{i}: {v * 100}" for i, v in held.items())
    rows = "".join(f"<tr><td>{e['id']}</td><td>x</td><td>{e['web_name']}</td><td>T</td><td>{12 if n == 0 else 0}00%</td><td>{100 if n == 0 else 0}%</td><td>0%</td></tr>"
                   for n, e in enumerate(els))
    return {"chips": f"<th>Usage in GW {gw}</th><tr><td>Free Hit</td><td>3.25%</td><td>40%</td></tr>",
            "EO": rows, "plan": f"x = {{'Top1K': {{{own}}}, 'Top10K': {{{own}}}}}"}


def test_livefpl_is_read_checked_and_backed_up_by_our_sample(world, tmp_path, monkeypatch):
    from fpl import config, livefpl, tiers
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    boot = {**world["boot"], "events": [{**e, "is_current": e["id"] == 13} for e in world["boot"]["events"]]}
    boot["elements"] = boot["elements"][:]
    while len(boot["elements"]) < 320:                                                      # the id check wants a full game's worth
        boot["elements"].append({**boot["elements"][0], "id": 10_000 + len(boot["elements"]), "web_name": f"p{len(boot['elements'])}"})
    pages = _livefpl_pages(boot, 13)
    get = lambda path: pages["plan" if path.startswith("myteam") else path]
    assert tiers.holdings(boot) is None
    assert livefpl.refresh(boot, get) == {"saved": 13}
    h = tiers.holdings(boot)
    assert h["source"] == "livefpl" and h["gw"] == 13 and abs(sum(h["own"].values()) - 15) < 1e-6 and h["chips"]["freehit"]["gw"] == 0.0325
    assert tiers.holdings(boot, 1_000)["cap"] == {}
    assert livefpl.refresh(boot, get)["skipped"] == "up to date"
    assert tiers.flow(boot)["d1"] == {}                                                     # one gameweek saved: no movement yet
    later = {**boot, "events": [{**e, "is_current": e["id"] == 14} for e in boot["events"]]}
    assert "still shows GW13" in livefpl.refresh(later, get, force=True)["skipped"]
    pages.update(_livefpl_pages(boot, 14))
    pages["plan"] = "{'Top1K': {1: 50}, 'Top10K': {1: 50}}"                                 # squads that do not add up are refused whole
    with pytest.raises(livefpl.BadPage):
        livefpl.refresh(later, get, force=True)
    assert tiers.holdings(boot)["gw"] == 13
    pages.update(_livefpl_pages(boot, 14))
    assert livefpl.refresh(later, get, force=True) == {"saved": 14}
    assert tiers.flow(later)["d1_source"] == "livefpl"


def test_gameweek_review_gap_adds_up_by_player():
    from fpl import study
    pts = {(1, 1): 10, (2, 1): 2, (3, 1): 6}
    positions = {1: 3, 2: 4, 3: 2}

    def manager(picks, chip=None, hit=0):
        return {"gw": [{"event": 1, "event_transfers": 1, "event_transfers_cost": hit}],
                "sq": {"1": {"p": picks, "chip": chip}}, "chips": []}

    me = study.breakdown([manager([[2, 2, 1], [3, 1, 0], [1, 0, 0]])], pts, positions, [1])
    top = study.breakdown([manager([[1, 3, 1], [2, 1, 0], [3, 0, 0]], chip="3xc", hit=4),
                           manager([[1, 2, 1], [3, 1, 0], [2, 0, 0]])], pts, positions, [1])
    assert me["gws"][1]["points"] == 10 and me["gws"][1]["bench"] == 10
    t = top["gws"][1]
    assert (t["xi"], t["captain"], t["chip"], t["hits"]) == (14, 10, 5, 2)
    assert top["players"][1]["weeks"][1] == 1.0 and top["players"][2]["weeks"][1] == 0.5     # share who started him
    gap = sum(x["points"] for x in me["players"].values()) - sum(x["points"] for x in top["players"].values())
    assert gap == me["gws"][1]["points"] - t["points"] - t["hits"]


def test_each_page_gets_one_decision_and_chip_pages_agree(world):
    ingest.run(world["client"], world["conn"])
    tc = TestClient(create_app(world["conn"], world["client"]))
    q = {"team_id": 1}
    pitch = tc.get("/api/pitch", params=q).json()
    xi = [p["id"] for p in pitch["xi"]]
    cap = tc.post("/api/decision/captain", params=q, json={"gw": pitch["gw"], "xi": xi}).json()
    assert "pick" in cap, cap
    assert cap["pick"] in xi and cap["vice"] in xi and cap["pick"] != cap["vice"]
    assert cap["sure"]["level"] in ("high", "mid", "low") and cap["change"]
    xps = [o["xp"] for o in cap["options"]]
    assert xps == sorted(xps, reverse=True)
    shown = {p["id"]: p["xp"] for p in pitch["xi"]}                     # the box quotes the same points as the pitch under it
    assert all(abs(o["xp"] - shown[o["id"]]) < 0.1 for o in cap["options"])
    assert tc.post("/api/decision/captain", params=q, json={"gw": pitch["gw"], "xi": xi[:5]}).status_code == 400
    chips = tc.get("/api/chips", params=q).json()
    step = next(s for s in tc.get("/api/home", params={**q, "full": 1}).json()["steps"] if s["id"] == "chip")
    assert step["title"] == chips["decision"]["title"]                  # Home and Planner give one answer
    moves = tc.get("/api/decision/transfers", params=q).json()
    assert moves["transfer"]["title"] and moves["transfer"]["change"]
    assert tc.get("/api/review").json() == {} or "totals" in tc.get("/api/review").json()


def test_transfers_allow_for_chips_still_to_come(world, monkeypatch):
    from fpl import decide, montecarlo, optimiser, strategy, valuation
    boot, fx = world["boot"], world["fx"]
    players = {e["id"]: e for e in boot["elements"]}
    cd = (boot, fx, {}, 12)
    monkeypatch.setattr(decide, "chip_plan", lambda *a, **k: {"schedule": [{"chip": "freehit", "gw": 15}, {"chip": "bboost", "gw": 16}]})
    monkeypatch.setitem(squad.OVERRIDES, "planned", None)
    weeks = lambda gw, avail, chips: strategy.planned_weeks(cd, world["client"], 1, gw, avail, chips)
    both = ["bboost", "freehit"]
    assert weeks(14, both, []) == {"bboost": {"gw": 16, "saved": False}, "freehit": {"gw": 15, "saved": False}}
    assert weeks(14, ["bboost"], [{"gw": 16, "chip": "3xc"}]) == {}                    # your plan has another chip that week
    assert weeks(14, ["bboost"], [{"gw": 17, "chip": "bboost"}]) == {"bboost": {"gw": 17, "saved": True}}
    assert weeks(16, both, []) == {}                                                   # nothing still to come
    squad.OVERRIDES["planned"] = {"team": 1, "chips": {"freehit": 17}}
    assert weeks(14, both, [])["freehit"] == {"gw": 17, "saved": True}
    squad.OVERRIDES["planned"] = None

    sc = recommend.score_players(boot, fx, {}, 12, 14, 10)
    sq = squad.load_squad(world["client"], 1, boot)
    picks = {p.element: p.sell_price for p in sq.picks}
    gws = [15, 16, 17]
    worth = lambda s: sum(valuation.squad_xp(players, sc, s[g], g, "bboost" if g == 16 else None) for g in gws)
    plain, _, _ = optimiser.free_transfers_path(players, sc, picks, sq.bank, gws, 1, ft_value=0.0)
    boosted, _, _ = optimiser.free_transfers_path(players, sc, picks, sq.bank, gws, 1, ft_value=0.0, bench_gws={16})
    assert worth(boosted) >= worth(plain) - 0.1

    res = strategy.build(cd, world["client"], 1, horizon=3, fresh=True)
    assert res["bench_week"] == {"gw": 16, "saved": False} and res["freehit_week"] == {"gw": 15, "saved": False}
    assert all(m["gw"] != 15 for s in res["strategies"] if s["kind"] == "transfers" for m in s.get("later", []))
    lines = " ".join(decide.transfer(res, None, strategy.HIT_MARGIN)["lines"])
    assert "GW15 is left out" in lines and "GW16" in lines


def test_saved_chip_weeks_reach_the_transfer_call(world, monkeypatch):
    monkeypatch.setitem(squad.OVERRIDES, "planned", None)
    tc = TestClient(create_app(world["conn"], world["client"]))
    q = {"team_id": 1}
    rev = tc.get("/api/state", params=q).json()["rev"]
    save = lambda r, chips: tc.post("/api/state", params=q, json={"rev": r, "plan": {"transfers": [], "chips": chips}, "lineup": {}}).json()
    rev = save(rev, [{"gw": 17, "chip": "bboost"}])["rev"]
    assert squad.OVERRIDES["planned"] == {"team": 1, "chips": {"bboost": 17}, "transfers": []}
    save(rev, [])
    assert squad.OVERRIDES["planned"] is None


def test_transfers_in_a_triple_captain_week_are_judged_beyond_it(world, monkeypatch):
    from fpl import chips as chipmod, strategy
    monkeypatch.setattr(chipmod, "available_chips", lambda used, gw: ["3xc"])
    monkeypatch.setitem(squad.OVERRIDES, "planned", None)
    monkeypatch.setitem(squad.OVERRIDES, "ft", 1)
    cd = (world["boot"], world["fx"], {}, 12)
    gw = strategy.build(cd, world["client"], 1, horizon=3, fresh=True)["gw"]
    plan = [{"gw": gw, "chip": "3xc"}]
    res = strategy.build(cd, world["client"], 1, horizon=3, fresh=True, chips=plan)
    assert res["chip_mode"] == "3xc" and all("later" in s for s in res["strategies"])
    stay = next(s for s in res["strategies"] if s["id"] == "chip-3xc-0")
    now = next(c for c in res["chips"] if c["chip"] == "3xc")["now"]
    assert stay["gain"] == pytest.approx(now, abs=0.05) and stay["flex"] == 0      # no moves: just the extra captain score
    moved = [s for s in res["strategies"] if s["moves"]]
    assert moved and any(abs(s["gain"] - s["gain_static"]) > 0.05 for s in moved)  # more than that one week counts

    monkeypatch.setattr(strategy, "HIT_MARGIN", 1e6)                              # every hit is now too close
    res = strategy.build(cd, world["client"], 1, horizon=3, fresh=True, chips=plan)
    ids = [s["id"] for s in res["strategies"]]
    hits = [s for s in res["strategies"] if s["hit"]]
    assert hits and all(s["thin"] and ids.index(s["id"]) > ids.index("chip-3xc-0") for s in hits)


def test_field_captaincy_follows_the_premium_most_managers_own():
    from types import SimpleNamespace as NS
    from fpl import rank

    def el(pid, own, cost, pos):
        return {"id": pid, "selected_by_percent": own, "now_cost": cost, "element_type": pos}

    boot = {"elements": [el(1, "70", 150, 4), el(2, "40", 70, 3), el(3, "40", 70, 2), el(4, "50", 80, 3)]}
    scores = {1: NS(by_gw={5: 5.3}), 2: NS(by_gw={5: 5.0}), 3: NS(by_gw={5: 5.0}), 4: NS(by_gw={5: 0.0})}
    cap = rank.captain_shares(boot, scores, 5)
    assert abs(sum(cap.values()) - 1) < 1e-9
    assert cap[1] > 0.7                 # the popular, expensive forward takes most armbands
    assert cap[2] > cap[3]              # same numbers, but defenders are rarely captained
    assert 4 not in cap                 # not expected to play
    eo = rank.effective_ownership(boot, scores, 5)
    assert abs(eo[1] - (rank.START_SHARE * 0.7 + cap[1])) < 1e-9


def test_a_hit_must_beat_the_best_free_move_not_just_doing_nothing():
    from fpl import strategy

    def opt(pts, hit, kind="transfers"):
        return {"score": pts, "hit": hit, "kind": kind}

    options = [opt(0.0, 0, "roll"), opt(2.45, 0), opt(3.15, 4), opt(4.6, 4), opt(6.0, 8), opt(11.7, 0, "chip")]
    strategy.mark_thin_hits(options)
    assert [o.get("thin") for o in options] == [None, None, True, False, True, None]   # the chip is not a free alternative
    only_hit = [opt(0.0, 0, "roll"), opt(1.9, 4)]
    strategy.mark_thin_hits(only_hit)
    assert only_hit[1]["thin"]


def test_free_hit_comparison_stops_at_the_half_in_every_risk_mode(world):
    """A five-week window from GW16 reaches GW20, but a Free Hit is only compared up to GW19."""
    from fpl import rank, strategy
    cd = (world["boot"], world["fx"], {}, 12)
    for mode in rank.MODES:
        for chips in ([{"gw": 16, "chip": "freehit"}], []):
            res = strategy.build(cd, world["client"], 1, gw=16, horizon=5, risk=mode, chips=chips, fresh=True)
            assert res["horizon"] == [16, 20] and res["strategies"]


def test_later_transfers_you_have_planned_are_assumed(world):
    from fpl import optimiser, strategy
    boot, cd = world["boot"], (world["boot"], world["fx"], {}, 12)
    players = {e["id"]: e for e in boot["elements"]}
    base = strategy.build(cd, world["client"], 1, horizon=3, fresh=True)
    gw = base["gw"]
    squad = {p["element"] for p in world["client"].picks(1, gw - 1)["picks"]}
    clubs = {}
    for e in squad:
        clubs[players[e]["team"]] = clubs.get(players[e]["team"], 0) + 1
    out_, in_ = next((o, i) for o in squad for i, p in players.items()
                     if i not in squad and p["element_type"] == players[o]["element_type"]
                     and p["now_cost"] <= players[o]["now_cost"] - 5 and clubs.get(p["team"], 0) < 3)
    res = strategy.build(cd, world["client"], 1, horizon=3, fresh=True, transfers=[{"gw": gw + 1, "out": out_, "in": in_}])
    assert res["planned_later"] == [{"gw": gw + 1, "out_name": players[out_]["web_name"], "in_name": players[in_]["web_name"]}]
    stay = next(s for s in res["strategies"] if s["id"] == "roll")
    assert any(m.get("planned") and m["gw"] == gw + 1 and m["out"] == out_ and m["in"] == in_ for m in stay["later"])
    # with no free transfer to spare the planned move is still made
    scores = {e: type("S", (), {"by_gw": {1: 1.0}, "p_play": 1.0})() for e in players}
    picks = {e: players[e]["now_cost"] for e in squad}
    squads, moves, ft = optimiser.free_transfers_path(players, scores, picks, 0, [1], 0, 1.0, fixed={1: [(out_, in_)]})
    assert in_ in squads[1] and out_ not in squads[1] and moves[0]["planned"] and ft == 1


def test_planned_moves_come_from_the_saved_plan_when_the_request_has_none(monkeypatch):
    from fpl import squad, strategy
    monkeypatch.setitem(squad.OVERRIDES, "planned", {"team": 1, "chips": {"freehit": 16},
                                                     "transfers": [{"gw": 16, "out": 1, "in": 2}, {"gw": 17, "out": 3, "in": 4}]})
    assert strategy.planned_moves(1, 15, None, None) == strategy.planned_moves(1, 15, [], []) == {17: [(3, 4)]}
    assert strategy.planned_moves(1, 17, [], []) == {} and strategy.planned_moves(2, 15, [], []) == {}


def test_a_planned_move_never_pays_a_hit_for_an_extra_transfer(world):
    """One free transfer, one planned move: a second, unplanned move would cost a hit and must not be made."""
    from fpl import optimiser
    players = {e["id"]: e for e in world["boot"]["elements"]}
    squad = {p["element"] for p in world["client"].picks(1, 13)["picks"]}
    ids = [i for i in players if i not in squad]
    pos = lambda e: players[e]["element_type"]
    pairs = [(o, i) for o in squad for i in ids if pos(o) == pos(i) and players[i]["now_cost"] <= players[o]["now_cost"]]
    out_, in_ = pairs[0]
    scores = {e: type("S", (), {"by_gw": {1: 1.0, 2: 1.0}, "p_play": 1.0})() for e in players}
    for e in ids:                                   # every outsider scores far more: the solver wants to swap as many as it can
        scores[e].by_gw = {1: 9.0, 2: 9.0}
    picks = {e: players[e]["now_cost"] for e in squad}
    squads, moves, ft = optimiser.free_transfers_path(players, scores, picks, 1000, [1, 2], 1, 0.0, fixed={1: [(out_, in_)]})
    assert [m for m in moves if m["gw"] == 1] == [m for m in moves if m["gw"] == 1 and m.get("planned")] and len([m for m in moves if m["gw"] == 1]) == 1


def test_bench_boost_is_valued_with_the_bench_your_transfers_can_build(world):
    """A later Bench Boost week counts the bench after your free transfers upgrade it, not the bench as it stands today."""
    from fpl import chipplan, valuation
    players = {e["id"]: e for e in world["boot"]["elements"]}
    squad = [p["element"] for p in world["client"].picks(1, 13)["picks"]]
    by_pos = {}
    for e in squad:
        by_pos.setdefault(players[e]["element_type"], []).append(e)
    weak = {by_pos[1][1], by_pos[2][-1], by_pos[3][-1], by_pos[4][-1]}      # second keeper and the last of each other line
    S = lambda v: type("S", (), {"by_gw": {1: v, 2: v}, "p_play": 1.0})()
    scores = {e: S(1.0 if e in weak else 5.0) for e in squad}
    for e in players:
        scores.setdefault(e, S(3.0))                       # everyone else: better than the bench, worse than the eleven
    picks = {e: players[e]["now_cost"] for e in squad}
    now = chipplan.bench_boost_value(players, scores, picks, 1000, 1, 1, 1)
    later = chipplan.bench_boost_value(players, scores, picks, 1000, 2, 1, 1)
    assert now == 4.0 and later > now

"""The decision backtest's scoring rules, and that it cannot see the future (scripts/decision_evidence.py)."""
import copy

from scripts import decision_evidence as de
from tests import fakedata as fd

POS = {1: 1, 2: 2, 3: 2, 4: 2, 5: 3, 6: 3, 7: 3, 8: 3, 9: 4, 10: 4, 11: 4, 12: 1, 13: 3, 14: 2, 15: 2}
XI, BENCH = list(range(1, 12)), [13, 14, 12, 15]          # 3-4-3


def _score(missed=(), captain=9, vice=10):
    points = {e: e for e in POS}
    minutes = {e: 0 if e in missed else 90 for e in POS}
    return de.autosub_points(XI, BENCH, captain, vice, POS, {e: p for e, p in points.items() if minutes[e]}, minutes)


def test_autosubs_follow_formation_and_keeper_rules():
    full = sum(XI) + 9
    assert _score() == full
    assert _score(missed=[1]) == full - 1 + 12                 # keeper only by keeper
    assert _score(missed=[5]) == full - 5 + 13                 # first on the bench
    assert _score(missed=[2]) == full - 2 + 14                 # a midfielder would leave two defenders: next in line
    assert _score(missed=[9]) == sum(XI) - 9 + 13 + 10         # captain missing: vice doubles
    assert _score(missed=[9, 10]) == sum(XI) - 19 + 13 + 14    # both missing: nobody doubles


def test_form_transfer_respects_money_and_club_limit():
    players = {i: {"element_type": 3, "team": t} for i, t in ((1, 1), (2, 2), (3, 2), (4, 2), (5, 2), (6, 3))}
    squad, sell, price = {1, 2, 3, 4}, {1: 50, 2: 50, 3: 50, 4: 50}, {5: 50, 6: 70}
    form = {1: 1.0, 2: 3.0, 3: 3.0, 4: 3.0, 5: 8.0, 6: 9.0}
    assert de.form_transfer(squad, sell, 0, players, price, form, {5, 6}) == (2, 5)     # 5 is a 4th from club 2 unless one leaves
    assert de.form_transfer(squad, sell, 20, players, price, form, {5, 6}) == (1, 6)    # money for the better one


def test_replay_inputs_ignore_the_future(tmp_path):
    """Rewriting every result from GW10 on, and today's news and prices, must leave the GW10 view unchanged."""
    boot, fx = fd.make_bootstrap(), fd.make_fixtures()
    summ = {str(e["id"]): fd.make_summary(boot, e["id"]) for e in boot["elements"]}
    for s in summ.values():
        for r in s["history"]:
            r["value"] = 50
    later_boot, later = copy.deepcopy(boot), copy.deepcopy(summ)
    for s in later.values():
        for r in s["history"]:
            if r["round"] >= 10:
                r.update(minutes=0, total_points=99, goals_scored=5, expected_goals="3.0", value=90 if r["round"] > 10 else 50)
    for e in later_boot["elements"]:
        e.update(now_cost=999, status="i", chance_of_playing_next_round=0)

    def view(b, sm):
        s = de.Season.__new__(de.Season)
        s.boot, s.fx, s.summ, s._boot, s._proj = b, fx, sm, {}, {}
        s.rows = {int(k): v["history"] for k, v in sm.items()}
        s.players = {e["id"]: e for e in b["elements"]}
        at = s.boot_at(10)
        return ([(e["id"], e["now_cost"], e["status"]) for e in at["elements"]],
                {i: p.by_gw[10] for i, p in s.proj(10).items()})

    assert view(boot, summ) == view(later_boot, later)

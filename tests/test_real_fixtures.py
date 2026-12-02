"""Shape checks against genuine API responses captured by scripts/capture_fixtures.py.
The fixtures contain personal data, so they are gitignored; the tests skip when absent."""
import json
from pathlib import Path

import pytest

from fpl import squad

REAL = Path(__file__).parent / "fixtures" / "real"
pytestmark = pytest.mark.skipif(not (REAL / "picks.json").exists(), reason="no real fixtures captured")


def load(name):
    return json.loads((REAL / f"{name}.json").read_text())


def test_real_shapes_match_code():
    hist, picks, transfers = load("history"), load("picks"), load("transfers")
    assert {"event", "event_transfers", "bank"} <= hist["current"][0].keys()
    assert {"event", "name"} <= hist["chips"][0].keys() if hist["chips"] else True
    assert {"element", "position", "is_captain", "is_vice_captain"} <= picks["picks"][0].keys()
    assert {"element_in", "element_in_cost", "element_out", "element_out_cost", "event", "time"} <= transfers[0].keys()
    assert {"player_first_name", "player_last_name"} <= load("entry").keys()


def test_real_squad_loads_and_bank_matches_history():
    boot, hist = load("bootstrap-static"), load("history")
    class C:
        entry = lambda s, t: load("entry")
        history = lambda s, t: hist
        picks = lambda s, t, gw: load("picks")
        transfers = lambda s, t: load("transfers")
    sq = squad.load_squad(C(), 1, boot)
    assert len(sq.picks) == 15
    assert sq.bank == hist["current"][-1]["bank"] - sum(
        t["element_in_cost"] - t["element_out_cost"] for t in load("transfers") if t["event"] == sq.next_gw)
    assert 1 <= sq.free_transfers <= 5

import pytest

from fpl import config


@pytest.fixture(autouse=True)
def _no_local_data(tmp_path, monkeypatch):
    """Tests run on synthetic players whose ids collide with real ones, so they must never read a developer's data/ folder
    (top-10k samples, LiveFPL snapshots, saved projections). With it, the crowd nudge moved synthetic projections and
    `base_xp` disagreed with the un-nudged valuation (25.9 vs 25.988). The tolerance was right; the inputs were not."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")

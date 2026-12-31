"""The saved projections every page reads (built by model.predict, rebuilt on Recalculate).

The small formula at the top is the app's first one; backtest.py still compares the current model against it.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

GOAL_PTS = {1: 10, 2: 6, 3: 5, 4: 4}
CS_PTS = {1: 4, 2: 4, 3: 1, 4: 0}
FDR_STEP = 0.10  # +-10% per FDR point around 3


@dataclass
class PlayerScore:
    total: float
    by_gw: dict[int, float]
    p_play: float
    start_prob: float
    per_game: float
    note: str = ""


def start_probability(p: dict, rows: list[dict], gws_played: int, ready_gw: int) -> float:
    recent = [r for r in rows if r["round"] <= ready_gw][-5:]
    if recent:
        return sum(min(r["minutes"], 90) for r in recent) / (90 * len(recent))
    return min(p.get("minutes", 0) / (90 * max(gws_played, 1)), 1.0)


def per_game_points(p: dict) -> float:
    mins = p.get("minutes", 0)
    pos = p["element_type"]
    form = float(p.get("form") or 0)
    if mins < 90:  # too little data for xG rates; lean on form/ppg
        return float(p.get("points_per_game") or form or 0)
    n90 = mins / 90
    xg, xa = float(p["expected_goals"]) / n90, float(p["expected_assists"]) / n90
    xgc = float(p["expected_goals_conceded"]) / n90
    model = 2 + GOAL_PTS[pos] * xg + 3 * xa + CS_PTS[pos] * math.exp(-xgc)
    if pos in (1, 2):
        model -= 0.25 * xgc
    if pos == 1:
        model += 1.0  # saves
    return 0.6 * model + 0.4 * form


# Projections (model.predict) cost ~0.2 s each. In the app they are computed once, saved to disk, and only rebuilt when
# the user presses "Recalculate projections" (hold mode). Outside the app (tests, scripts) the cache is keyed on the data
# objects so it can never go stale.
PROJ: dict = {"hold": False, "data": {}, "at": None}
_SCORES: dict = {}


def _disk(key):
    import pickle, hashlib
    from . import config
    d = config.DATA_DIR / "proj"
    return d, d / (hashlib.md5(repr(key).encode()).hexdigest() + ".pkl"), pickle


def reset_projections() -> None:
    """Forget every saved projection so the next request recomputes from the latest data."""
    PROJ["data"].clear()
    PROJ["at"] = None
    _SCORES.clear()
    try:
        d, _, _ = _disk(0)
        for f in d.glob("*.pkl"):
            f.unlink()
    except OSError:
        pass


def _project(boot, fixtures, summaries, gws, next_gw):
    from . import model
    return model.predict(boot, fixtures, summaries or {}, gws, as_of=next_gw, dist_gws=6)


def project_aside() -> list[str]:
    """Work out the projections every page asks for from the latest data and leave them in data/proj/next, for adopt() to swap in.
    Run as its own process (python -m fpl.recommend): it takes many seconds of pure calculation, which would hold up every page."""
    import pickle
    from . import db, service
    from .squad import gw_context
    boot, fixtures, summaries, _ready = service.load_ingested(db.connect())
    nxt = gw_context(boot["events"])[1]
    folder = _disk(0)[0] / "next"
    folder.mkdir(parents=True, exist_ok=True)
    for f in folder.iterdir():                      # left over from a run that was stopped
        f.unlink()
    made = {}
    for last in sorted({min(38, nxt + 4), 38}):
        gws = list(range(nxt, last + 1))
        made[_disk((tuple(gws), nxt))[1].name] = pickle.dumps(_project(boot, fixtures, summaries, gws, nxt))
    for name, body in made.items():
        (folder / name).write_bytes(body)
    return list(made)


def adopt() -> bool:
    """Swap in what project_aside() left. Pages keep answering from the old figures until this moment."""
    d = _disk(0)[0]
    new = sorted((d / "next").glob("*.pkl"))
    if not new:
        return False
    names = {f.name for f in new}
    for f in new:
        f.replace(d / f.name)
    for f in d.glob("*.pkl"):
        if f.name not in names:
            f.unlink()
    PROJ["data"].clear()
    PROJ["at"] = None
    _SCORES.clear()
    return True


def projections_at():
    """ISO time the saved projections were calculated (None if not yet)."""
    if PROJ["at"]:
        return PROJ["at"]
    try:
        d, _, _ = _disk(0)
        fs = list(d.glob("*.pkl"))
        if fs:
            from datetime import datetime, timezone
            PROJ["at"] = datetime.fromtimestamp(min(f.stat().st_mtime for f in fs), timezone.utc).isoformat()
    except OSError:
        pass
    return PROJ["at"]


def score_players(boot: dict, fixtures: list[dict], summaries: dict | None = None,
                  ready_gw: int = 0, next_gw: int | None = None, horizon: int = 5) -> dict:
    """Live projections: model v2 (see model.py) for next_gw .. next_gw+horizon-1, using every finished fixture."""
    from . import model
    from .squad import gw_context
    next_gw = next_gw or gw_context(boot["events"])[1]
    gws = list(range(next_gw, min(38, next_gw + horizon - 1) + 1))
    if PROJ["hold"]:
        key = (tuple(gws), next_gw)
        if key in PROJ["data"]:
            return PROJ["data"][key]
        d, f, pickle = _disk(key)
        try:
            out = pickle.loads(f.read_bytes())
        except Exception:
            out = None
        if out is None:
            out = _project(boot, fixtures, summaries, gws, next_gw)
            try:
                from datetime import datetime, timezone
                d.mkdir(parents=True, exist_ok=True)
                f.write_bytes(pickle.dumps(out))
                PROJ["at"] = PROJ["at"] or datetime.now(timezone.utc).isoformat()
            except Exception:
                pass
        PROJ["data"][key] = out
        return out
    key = (id(boot), id(fixtures), id(summaries), tuple(gws), next_gw)
    hit = _SCORES.get(key)
    if hit:
        return hit[0]
    out = model.predict(boot, fixtures, summaries or {}, gws, as_of=next_gw)
    if len(_SCORES) >= 8:
        _SCORES.pop(next(iter(_SCORES)))
    _SCORES[key] = (out, boot, fixtures, summaries)      # hold refs so ids stay unique
    return out


if __name__ == "__main__":
    print("projected", len(project_aside()), "sets")

"""First-cut recommender: expected points over a fixture horizon + transfer search.

Deliberately simple and explainable. Model per player per fixture:
  points ~= appearance(2) + goals*xG/90 + 3*xA/90 + clean sheet (exp(-xGC/90)*pts) - GC penalty
  blended 60/40 with FPL 'form' (points per game), x fixture multiplier from FDR,
  x P(starts) from recent minutes, x P(available) from chance_of_playing / status.
Only gameweeks that are finished AND data_checked feed the recent-minutes signal.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import combinations

from . import rules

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


def team_fixture_map(fixtures: list[dict], gws: list[int]) -> dict[int, dict[int, list[int]]]:
    """{team: {gw: [fdr of each fixture]}} for unfinished fixtures in `gws`."""
    out: dict[int, dict[int, list[int]]] = {}
    for f in fixtures:
        gw = f.get("event")
        if gw not in gws or f.get("finished"):
            continue
        out.setdefault(f["team_h"], {}).setdefault(gw, []).append(f["team_h_difficulty"])
        out.setdefault(f["team_a"], {}).setdefault(gw, []).append(f["team_a_difficulty"])
    return out


def availability(p: dict) -> tuple[float, str]:
    c = p.get("chance_of_playing_next_round")
    status = p.get("status", "a")
    if c is not None:
        return c / 100, p.get("news", "")
    if status in ("i", "s", "u", "n"):
        return 0.0, p.get("news", "") or f"status {status}"
    return 1.0, ""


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
_DIR = None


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
    from . import model, odds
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
            out = model.predict(boot, fixtures, summaries or {}, gws, as_of=next_gw, params=odds.params(boot), dist_gws=6)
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
    out = model.predict(boot, fixtures, summaries or {}, gws, as_of=next_gw, params=odds.params(boot))
    if len(_SCORES) >= 8:
        _SCORES.pop(next(iter(_SCORES)))
    _SCORES[key] = (out, boot, fixtures, summaries)      # hold refs so ids stay unique
    return out


def score_players_v1(boot: dict, fixtures: list[dict], summaries: dict | None = None,
                     ready_gw: int = 0, next_gw: int | None = None, horizon: int = 5) -> dict[int, PlayerScore]:
    """Original first-cut model, kept for reference/comparison."""
    from .squad import gw_context
    summaries = summaries or {}
    cur, nxt = gw_context(boot["events"])
    next_gw = next_gw or nxt
    gws = list(range(next_gw, next_gw + horizon))
    tmap = team_fixture_map(fixtures, gws)
    played = max(cur if boot_gw_done(boot, cur) else cur - 1, 1)
    out = {}
    for p in boot["elements"]:
        rows = (summaries.get(str(p["id"])) or summaries.get(p["id"]) or {}).get("history", [])
        pg = per_game_points(p)
        pp, news = availability(p)
        sp = start_probability(p, rows, played, ready_gw)
        by_gw = {}
        for gw in gws:
            fdrs = tmap.get(p["team"], {}).get(gw, [])
            by_gw[gw] = round(sum(pg * (1 + FDR_STEP * (3 - d)) for d in fdrs) * sp * pp, 3)
        out[p["id"]] = PlayerScore(round(sum(by_gw.values()), 3), by_gw, pp, round(sp, 2), round(pg, 2), news)
    return out


def boot_gw_done(boot, gw) -> bool:
    return any(e["id"] == gw and e.get("finished") for e in boot["events"])


@dataclass
class Move:
    outs: list[int]
    ins: list[int]
    gain: float          # raw horizon points gained
    hit: int             # points cost (4 per transfer beyond free)
    net: float
    cost_delta: int      # tenths of £m spent
    reason: str = ""


def _team_ok(squad_ids, boot_by_id, outs, ins) -> bool:
    ids = [i for i in squad_ids if i not in outs] + list(ins)
    counts: dict[int, int] = {}
    for i in ids:
        t = boot_by_id[i]["team"]
        counts[t] = counts.get(t, 0) + 1
        if counts[t] > rules.MAX_PER_TEAM:
            return False
    return len(set(ids)) == len(ids)


def single_swaps(boot: dict, squad, scores: dict[int, PlayerScore]) -> list[Move]:
    """Every improving 1-for-1 swap within budget/team limits, best gain first."""
    by_id = {p["id"]: p for p in boot["elements"]}
    squad_ids = [p.element for p in squad.picks]
    sell = {p.element: p.sell_price for p in squad.picks}
    hit1 = rules.HIT_COST * max(0, 1 - squad.free_transfers)
    singles: list[Move] = []
    for out in squad_ids:
        po = by_id[out]
        for cand in by_id.values():
            if cand["id"] in squad_ids or cand["element_type"] != po["element_type"]:
                continue
            if scores[cand["id"]].p_play < 0.75:
                continue
            if cand["now_cost"] > sell[out] + squad.bank:
                continue
            if not _team_ok(squad_ids, by_id, {out}, [cand["id"]]):
                continue
            g = scores[cand["id"]].total - scores[out].total
            if g > 0:
                singles.append(Move([out], [cand["id"]], round(g, 2), hit1,
                                    round(g - hit1, 2), cand["now_cost"] - sell[out]))
    singles.sort(key=lambda m: m.gain, reverse=True)
    return singles


def suggest_transfers(boot: dict, squad, scores: dict[int, PlayerScore], top: int = 8,
                      pair_pool: int = 25) -> list[Move]:
    by_id = {p["id"]: p for p in boot["elements"]}
    squad_ids = [p.element for p in squad.picks]
    free = squad.free_transfers

    def hit(n): return rules.HIT_COST * max(0, n - free)

    singles = single_swaps(boot, squad, scores)

    moves = list(singles)
    pool = singles[:pair_pool]
    for a, b in combinations(pool, 2):
        if a.outs[0] == b.outs[0] or a.ins[0] == b.ins[0]:
            continue
        outs, ins = a.outs + b.outs, a.ins + b.ins
        spend = a.cost_delta + b.cost_delta
        if spend > squad.bank or not _team_ok(squad_ids, by_id, set(outs), ins):
            continue
        g = a.gain + b.gain
        moves.append(Move(outs, ins, round(g, 2), hit(2), round(g - hit(2), 2), spend))

    # best net per distinct (outs, ins) set, dedupe by outs to keep suggestions varied
    moves.sort(key=lambda m: m.net, reverse=True)
    seen, result = set(), []
    for m in moves:
        key = frozenset(m.outs)
        if key in seen:
            continue
        seen.add(key)
        m.reason = explain(m, by_id, scores)
        result.append(m)
        if len(result) >= top:
            break
    return result


def explain(m: Move, by_id, scores) -> str:
    parts = []
    for o, i in zip(m.outs, m.ins):
        so, si = scores[o], scores[i]
        parts.append(f'{by_id[o]["web_name"]} ({so.total:.1f}) -> {by_id[i]["web_name"]} ({si.total:.1f})')
    hit = f", -{m.hit} hit" if m.hit else ""
    return "; ".join(parts) + f": +{m.gain:.1f} pts over horizon{hit}"


def captain_options(squad, scores, next_gw, n=3):
    ranked = sorted(squad.picks[:11], key=lambda p: scores[p.element].by_gw.get(next_gw, 0), reverse=True)
    return [(p.element, scores[p.element].by_gw.get(next_gw, 0)) for p in ranked[:n]]

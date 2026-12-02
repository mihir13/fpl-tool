"""Model-based fixture difficulty: expected goals for/against each club, not just FPL's 1-5 rating.

Built from the same team-strength model the projections use (xG/xGA blended with real goals, recent games
weighted more, shrunk towards the league average), then adjusted for who is missing:
  attack  = club's goals-for rate vs league average       defence = goals-against rate vs league average
  xGF(T v O, venue) = league avg x attack[T] x defence[O] x venue factor
  missing = share of a club's minutes held by injured/suspended/doubtful players; it lowers that club's attack
Difficulty for T is 1 (easiest) .. 5 (hardest) from the expected goal difference of the match.
"""
from __future__ import annotations

from .model import Context, Params

_MEMO: dict = {}


def context(boot, fixtures, summaries, as_of: int) -> Context:
    key = (as_of, sum(1 for f in fixtures if f.get("finished")), len(summaries))
    if _MEMO.get("key") != key:
        _MEMO.update(key=key, ctx=Context(boot, fixtures, summaries, as_of, Params()))
    return _MEMO["ctx"]


def missing_share(boot) -> dict[int, float]:
    tot: dict[int, float] = {}
    out: dict[int, float] = {}
    for e in boot["elements"]:
        m = e.get("minutes") or 0
        tot[e["team"]] = tot.get(e["team"], 0) + m
        chance = e.get("chance_of_playing_next_round")
        if e.get("status") in ("i", "s", "u") or (chance is not None and chance <= 50):
            out[e["team"]] = out.get(e["team"], 0) + m
    return {t: out.get(t, 0) / tot[t] for t in tot if tot[t]}


def form(fixtures, team: int, as_of: int, n: int = 5) -> list[str]:
    games = sorted((f for f in fixtures if f.get("finished") and f.get("event") and f["event"] < as_of
                    and team in (f["team_h"], f["team_a"]) and f.get("team_h_score") is not None),
                   key=lambda f: f["event"])[-n:]
    res = []
    for f in games:
        a, b = (f["team_h_score"], f["team_a_score"]) if f["team_h"] == team else (f["team_a_score"], f["team_h_score"])
        res.append("W" if a > b else "D" if a == b else "L")
    return res


def team_table(boot, fixtures, summaries, as_of: int) -> dict[int, dict]:
    ctx = context(boot, fixtures, summaries, as_of)
    miss = missing_share(boot)
    out = {}
    for t in boot["teams"]:
        i = t["id"]
        m = miss.get(i, 0.0)
        att = ctx.att.get(i, 1.0) * (1 - 0.5 * m)
        out[i] = {"att": att, "dfn": ctx.dfn.get(i, 1.0), "missing": round(m, 3),
                  "xgf": round(ctx.avg * att, 2), "xga": round(ctx.avg * ctx.dfn.get(i, 1.0), 2),
                  "form": form(fixtures, i, as_of)}
    return out


def match(ctx, tt: dict, team: int, opp: int, home: bool) -> dict:
    """Expected goals for `team` vs `opp` and the 1-5 difficulty for `team`."""
    xgf = ctx.avg * tt[team]["att"] * tt[opp]["dfn"] * ctx.venue(home)
    xga = ctx.avg * tt[opp]["att"] * tt[team]["dfn"] * ctx.venue(not home)
    edge = xgf - xga
    d = 3 - max(-2.0, min(2.0, edge / 0.55))
    return {"xgf": round(xgf, 2), "xga": round(xga, 2), "mdr": int(round(max(1, min(5, d))))}

"""Projection model v2: expected FPL points per player per fixture, built from components.

For every fixture a player is expected to play in:
  appearance pts     from P(>=60 min) and P(sub appearance), learned from recent minutes (decayed)
  goals / assists    player xG/xA per 90 (shrunk to last season + position average) x expected minutes
                     x opponent defensive weakness x home/away factor
  clean sheet / GC   Poisson on the opponent's expected goals (team attack x our defence x venue)
  saves (GK), bonus, defensive contribution (2 pts when the threshold is hit), yellow/red cards
Everything uses only rounds before `as_of`, so the same code runs live and in the backtest.
Scoring values are read from the game's own config (bootstrap `game_config.scoring`).
"""
from __future__ import annotations

import copy
import math
import re
from dataclasses import dataclass, field
from datetime import date

DEFAULT_SCORING = {
    "long_play": 2, "short_play": 1, "goals_conceded": {"DEF": -1, "FWD": 0, "GKP": -1, "MID": 0},
    "saves": 1, "goals_scored": {"DEF": 6, "FWD": 4, "GKP": 10, "MID": 5}, "assists": 3,
    "clean_sheets": {"DEF": 4, "FWD": 0, "GKP": 4, "MID": 1}, "yellow_cards": -1, "red_cards": -3,
    "defensive_contribution": {"DEF": 2, "FWD": 2, "GKP": 0, "MID": 2}}
POS_KEY = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}
DEFCON_THRESHOLD = {2: 10, 3: 12, 4: 12}


@dataclass
class Params:
    half_life_rates: float = 10.0     # GWs: how fast old matches fade for per-90 rates
    half_life_minutes: float = 2.0    # GWs: how fast old matches fade for minutes/role; backtest GW5-16: RMSE 2.712 -> 2.701, better in 10 of 12 weeks
    goal_blend: float = 0.10          # weight on actual goals vs xG in the scoring rate
    n0_player: float = 4.0            # pseudo-90s of last-season rate
    n0_pos: float = 2.0               # pseudo-90s of position-average rate
    team_k: float = 4.0               # pseudo-games shrinking team strength to average
    team_goal_blend: float = 0.4      # weight on goals vs xG for team strength
    cs_scale: float = 1.0             # multiplier on opponent expected goals for clean-sheet odds
    attack_ratio_power: float = 1.0   # how strongly opponent weakness scales attacking returns
    minutes_prior_weight: float = 1.0
    half_life_team: float = 8.0       # GWs: how fast old matches fade for team attack/defence strength
    opp_adjust: bool = True           # rate teams against the quality of opposition they actually faced
    player_opp_power: float = 0.0     # OFF: tested (GW+1, +3, +5 backtests), no gain; scales past goals/xG/assists by opponent ease
    fpl_rating_weight: float = 0.5    # blend FPL's 1-5 team rating into team strength (0 = results only); backtest GW5-14: RMSE -0.5% (1 wk) to -0.8% (5 wk)
    fpl_rating_power: float = 1.0     # >1 exaggerates the ratings' spread, <1 flattens it
    market: dict | None = None        # {(home id, away id): (home xG, away xG)} from betting odds (odds.py)
    market_weight: float = 0.0        # 0 = ignore the market, 1 = use only the market for team expected goals


@dataclass
class PlayerScore:
    total: float
    by_gw: dict
    p_play: float
    start_prob: float
    per_game: float
    note: str = ""
    haul: dict = field(default_factory=dict)     # gw -> P(>=9 points), calibrated (see dist.py); only the first dist_gws weeks
    sd: dict = field(default_factory=dict)       # gw -> sd of points


def _w(as_of: int, r: int, half_life: float) -> float:
    return 0.5 ** (max(as_of - 1 - r, 0) / half_life)


def banned_rounds(rows: list[dict]) -> set[int]:
    """Gameweeks that say nothing about a player's place in the team: matches missed through a ban, and the one cut short by the red card.

    Read from his cards, since FPL keeps no record of past bans: 5 yellows by GW19 cost one match, 10 by GW32 two, 15 three. A red
    card costs one to three, so up to three straight blanks after it count."""
    out: set[int] = set()
    yellows = 0
    rows = sorted(rows, key=lambda r: r["round"])
    for i, r in enumerate(rows):
        before, yellows = yellows, yellows + (r.get("yellow_cards") or 0)
        red = bool(r.get("red_cards"))
        length = 3 if red else next((n for at, last, n in ((5, 19, 1), (10, 32, 2), (15, 38, 3)) if before < at <= yellows and r["round"] <= last), 0)
        if red and r["minutes"] < 60:
            out.add(r["round"])
        for x in rows[i + 1:i + 1 + length]:
            if x["minutes"]:
                break
            out.add(x["round"])
    return out


def _pois_cs_and_gc(lam: float) -> tuple[float, float]:
    """P(0 goals) and E[floor(G/2)] for G ~ Poisson(lam)."""
    p0 = math.exp(-lam)
    e, p = 0.0, p0
    for k in range(0, 15):
        if k:
            p *= lam / k
        e += (k // 2) * p
    return p0, e


def _missing_share(boot) -> dict[int, float]:
    """Share of each club's minutes held by players flagged out or <=50% to play (from FPL news)."""
    tot: dict[int, float] = {}
    out: dict[int, float] = {}
    for e in boot["elements"]:
        m = e.get("minutes") or 0
        tot[e["team"]] = tot.get(e["team"], 0) + m
        chance = e.get("chance_of_playing_next_round")
        if e.get("status") in ("i", "s", "u") or (chance is not None and chance <= 50):
            out[e["team"]] = out.get(e["team"], 0) + m
    return {t: out.get(t, 0) / tot[t] for t in tot if tot[t]}


class Context:
    """Everything derived once per (as_of, data) pair: team strengths, venue factors, position priors."""

    def __init__(self, boot, fixtures, summaries, as_of: int, params: Params):
        self.p, self.as_of = params, as_of
        self.players = {e["id"]: e for e in boot["elements"]}
        self.teams = boot.get("teams", [])
        self.sc = (boot.get("game_config") or {}).get("scoring") or DEFAULT_SCORING
        fx_by_id = {f["id"]: f for f in fixtures}
        self.rows: dict[int, list[dict]] = {}
        for pid, s in summaries.items():
            pid = int(pid)
            if pid not in self.players:
                continue
            rows = [r for r in s.get("history", []) if r["round"] < as_of
                    and (fx_by_id.get(r.get("fixture"), {}).get("finished", True))]
            self.rows[pid] = sorted(rows, key=lambda r: r["round"])
        self.past = {int(pid): s.get("history_past", []) for pid, s in summaries.items() if int(pid) in self.players}
        self._team_strength(fixtures, fx_by_id)
        self._position_priors()
        self.missing = _missing_share(boot)

    # -- team strength --------------------------------------------------
    def _team_strength(self, fixtures, fx_by_id):
        xg: dict[tuple[int, bool], float] = {}
        for pid, rows in self.rows.items():
            for r in rows:
                if r.get("fixture") is None:
                    continue
                key = (r["fixture"], bool(r.get("was_home")))
                xg[key] = xg.get(key, 0.0) + float(r.get("expected_goals") or 0)
        games: dict[int, list[tuple]] = {}
        for f in fixtures:
            if not f.get("finished") or f.get("event") is None or f["event"] >= self.as_of:
                continue
            if f.get("team_h_score") is None:
                continue
            bl = self.p.team_goal_blend
            hx, ax = xg.get((f["id"], True)), xg.get((f["id"], False))
            hF = f["team_h_score"] if hx is None else bl * f["team_h_score"] + (1 - bl) * hx
            aF = f["team_a_score"] if ax is None else bl * f["team_a_score"] + (1 - bl) * ax
            games.setdefault(f["team_h"], []).append((f["event"], hF, aF, True, f["team_a"]))
            games.setdefault(f["team_a"], []).append((f["event"], aF, hF, False, f["team_h"]))
        allF = [g[1] for gs in games.values() for g in gs]
        self.avg = (sum(allF) / len(allF)) if allF else 1.35
        home = [g[1] for gs in games.values() for g in gs if g[3]]
        away = [g[1] for gs in games.values() for g in gs if not g[3]]
        self.home_fac = (sum(home) / len(home) / self.avg) if home else 1.1
        self.away_fac = (sum(away) / len(away) / self.avg) if away else 0.9
        self.att: dict[int, float] = {}
        self.dfn: dict[int, float] = {}
        K, hl = self.p.team_k, self.p.half_life_team
        for t, gs in games.items():
            ws = [_w(self.as_of, g[0], hl) for g in gs]
            sw = sum(ws)
            self.att[t] = ((sum(w * g[1] for w, g in zip(ws, gs)) + K * self.avg) / (sw + K)) / self.avg
            self.dfn[t] = ((sum(w * g[2] for w, g in zip(ws, gs)) + K * self.avg) / (sw + K)) / self.avg
        if self.p.opp_adjust and games:
            # a defence that faced weak attacks looks better than it is: refit each side against its opponents' strength
            for _ in range(10):
                na, nd = {}, {}
                for t, gs in games.items():
                    ws = [_w(self.as_of, g[0], hl) for g in gs]
                    ven = [self.home_fac if g[3] else self.away_fac for g in gs]
                    ven_o = [self.away_fac if g[3] else self.home_fac for g in gs]
                    num_a = sum(w * g[1] for w, g in zip(ws, gs)) + K * self.avg
                    den_a = sum(w * self.avg * self.dfn.get(g[4], 1.0) * v for w, g, v in zip(ws, gs, ven)) + K * self.avg
                    num_d = sum(w * g[2] for w, g in zip(ws, gs)) + K * self.avg
                    den_d = sum(w * self.avg * self.att.get(g[4], 1.0) * v for w, g, v in zip(ws, gs, ven_o)) + K * self.avg
                    na[t], nd[t] = num_a / den_a, num_d / den_d
                ma, md = sum(na.values()) / len(na), sum(nd.values()) / len(nd)
                self.att = {t: v / ma for t, v in na.items()}
                self.dfn = {t: v / md for t, v in nd.items()}
        w = self.p.fpl_rating_weight
        if w > 0:
            self._blend_fpl_ratings(w)

    def _blend_fpl_ratings(self, w: float):
        """Pull each team's attack/defence strength towards FPL's published 1-5 overall rating (the one behind its fixture difficulty)."""
        q = {t["id"]: ((t.get("strength_overall_home") or 0) + (t.get("strength_overall_away") or 0)) / 2 for t in self.teams}
        if not q or not all(q.values()):
            return
        mq, pw = sum(q.values()) / len(q), self.p.fpl_rating_power
        for i in self.att:
            if i in q:
                self.att[i] = (1 - w) * self.att[i] + w * (q[i] / mq) ** pw
                self.dfn[i] = (1 - w) * self.dfn[i] + w * (mq / q[i]) ** pw       # a stronger team also concedes less

    def venue(self, home: bool) -> float:
        return self.home_fac if home else self.away_fac

    # -- position priors (per 90 over players with real minutes) ------------
    def _position_priors(self):
        agg: dict[int, dict[str, float]] = {}
        for pid, rows in self.rows.items():
            pos = self.players[pid]["element_type"]
            a = agg.setdefault(pos, {"m": 0.0, "xg": 0.0, "xa": 0.0, "bonus": 0.0, "saves": 0.0, "yel": 0.0,
                                     "dc_hit": 0.0, "dc_n": 0.0, "m60": 0.0, "m60n": 0.0, "play60": 0.0, "n": 0.0})
            for r in rows:
                a["n"] += 1
                if r["minutes"] >= 60:
                    a["play60"] += 1
                    a["m60"] += r["minutes"]; a["m60n"] += 1
                    a["dc_n"] += 1
                    a["dc_hit"] += r.get("defensive_contribution", 0) >= DEFCON_THRESHOLD.get(pos, 99)
                a["m"] += r["minutes"]
                a["xg"] += float(r.get("expected_goals") or 0)
                a["xa"] += float(r.get("expected_assists") or 0)
                a["bonus"] += r.get("bonus") or 0
                a["saves"] += r.get("saves") or 0
                a["yel"] += r.get("yellow_cards") or 0
        self.prior: dict[int, dict[str, float]] = {}
        for pos, a in agg.items():
            n90 = max(a["m"] / 90, 1.0)
            self.prior[pos] = {"xg": a["xg"] / n90, "xa": a["xa"] / n90, "bonus": a["bonus"] / n90,
                               "saves": a["saves"] / n90, "yel": a["yel"] / n90,
                               "dc": a["dc_hit"] / max(a["dc_n"], 1), "m60avg": a["m60"] / max(a["m60n"], 1),
                               "p60": a["play60"] / max(a["n"], 1)}

    def pri(self, pos: int) -> dict[str, float]:
        return self.prior.get(pos) or {"xg": 0.1, "xa": 0.08, "bonus": 0.2, "saves": 0.0, "yel": 0.1,
                                       "dc": 0.1, "m60avg": 80.0, "p60": 0.4}


class PlayerModel:
    """Per-player rates and minutes expectations from the context."""

    def __init__(self, ctx: Context, pid: int):
        p, c = ctx.p, ctx
        el = c.players[pid]
        pos = el["element_type"]
        rows = c.rows.get(pid, [])
        pr = c.pri(pos)
        last = next((s for s in reversed(c.past.get(pid, [])) if s.get("minutes", 0) >= 900), None)
        # --- minutes / role
        # a ban says nothing about his place, so those matches are skipped and older ones move up to fill the gap
        off = banned_rounds(rows)
        wm = [0.0 if r["round"] in off else _w(c.as_of - sum(o > r["round"] for o in off), r["round"], p.half_life_minutes) for r in rows]
        sw = sum(wm)
        a = p.minutes_prior_weight
        prior60 = pr["p60"] if not last else min(0.95, max(0.1, 0.5 * last["minutes"] / 3000 + 0.5 * pr["p60"]))
        if not rows:
            prior60 = prior60 * 0.5
        self.p60 = (sum(w for w, r in zip(wm, rows) if r["minutes"] >= 60) + a * prior60) / (sw + a)
        self.p_sub = sum(w for w, r in zip(wm, rows) if 0 < r["minutes"] < 60) / (sw + a)
        played = [r["minutes"] for r in rows if r["minutes"] >= 60]
        self.m60avg = (sum(played) / len(played)) if played else pr["m60avg"]
        # expected minutes: decayed mean of minutes actually played, so a start cut short at 55 counts as 55, not as a 20-minute cameo.
        # The 60+/sub split only supplies the prior. Backtest GW5-16: points RMSE 2.711 -> 2.706, minutes RMSE unchanged,
        # over-predicts minutes for regular starters who are sometimes hooked early (62 vs 51 actual).
        prior_min = self.p60 * self.m60avg + self.p_sub * 20
        self.exp_min = (sum(w * r["minutes"] for w, r in zip(wm, rows)) + a * prior_min) / (sw + a)
        # --- per-90 rates, decayed, shrunk to last season and position average
        wr = [_w(c.as_of, r["round"], p.half_life_rates) for r in rows]
        n90 = sum(w * r["minutes"] / 90 for w, r in zip(wr, rows))

        pw = p.player_opp_power

        def ease(r):   # >1 when the opponent's defence was weak (or we were at home): returns against them count for less
            if not pw:
                return 1.0
            f = c.dfn.get(r.get("opponent_team"), 1.0) * c.venue(bool(r.get("was_home")))
            return max(f, 0.3) ** pw

        def rate(field_fn, prior_key, past_key=None, adj=False):
            s = sum(w * field_fn(r) / (ease(r) if adj else 1.0) for w, r in zip(wr, rows))
            pp = pr[prior_key]
            num, den = s + p.n0_pos * pp, n90 + p.n0_pos
            if last and last["minutes"] >= 900:
                lp = last[past_key] if past_key else None
                if lp is not None:
                    lp90 = float(lp) / (last["minutes"] / 90)
                    num += p.n0_player * lp90
                    den += p.n0_player
            return num / den

        bl = p.goal_blend
        xg = rate(lambda r: float(r.get("expected_goals") or 0), "xg", "expected_goals", adj=True)
        gl = rate(lambda r: float(r.get("goals_scored") or 0), "xg", "goals_scored", adj=True)
        xa = rate(lambda r: float(r.get("expected_assists") or 0), "xa", "expected_assists", adj=True)
        asv = rate(lambda r: float(r.get("assists") or 0), "xa", "assists", adj=True)
        self.g90 = (1 - bl) * xg + bl * gl
        self.a90 = (1 - bl) * xa + bl * asv
        self.bonus90 = rate(lambda r: float(r.get("bonus") or 0), "bonus", "bonus")
        self.saves90 = rate(lambda r: float(r.get("saves") or 0), "saves", "saves") if pos == 1 else 0.0
        self.yel90 = rate(lambda r: float(r.get("yellow_cards") or 0), "yel", "yellow_cards")
        # defensive-contribution hit rate when playing 60+
        th = DEFCON_THRESHOLD.get(pos)
        if th:
            apps = [(w, r) for w, r in zip(wm, rows) if r["minutes"] >= 60]
            hit = sum(w * (r.get("defensive_contribution", 0) >= th) for w, r in apps)
            sw2 = sum(w for w, _ in apps)
            self.dc = (hit + 3.0 * pr["dc"]) / (sw2 + 3.0)
        else:
            self.dc = 0.0
        self.has_rows = bool(rows)

    def fixture_components(self, ctx: Context, pos: int, team: int, opp: int, home: bool, k: int | None = None) -> dict:
        """Expected FPL points for one fixture, split into where they come from (they sum to fixture_points)."""
        sc, p = ctx.sc, ctx.p
        key = POS_KEY[pos]
        miss = getattr(ctx, "missing", {}) if k == 0 else {}      # news flags describe the next round only
        price = p.market.get((team, opp) if home else (opp, team)) if p.market and p.market_weight > 0 else None
        lam_for = ctx.avg * ctx.att.get(team, 1.0) * ctx.dfn.get(opp, 1.0) * ctx.venue(home) * (1 - 0.5 * miss.get(team, 0.0))
        lam_opp = ctx.avg * ctx.att.get(opp, 1.0) * ctx.dfn.get(team, 1.0) * ctx.venue(not home) * p.cs_scale * (1 - 0.5 * miss.get(opp, 0.0))
        ratio_att = (ctx.dfn.get(opp, 1.0) * ctx.venue(home) * (1 - 0.5 * miss.get(team, 0.0))) ** p.attack_ratio_power
        opp_shots = ctx.att.get(opp, 1.0) * ctx.venue(not home)
        if price:               # pull both sides' expected goals towards what the betting market implies (geometric blend)
            w = p.market_weight
            mk_for, mk_opp = price if home else price[::-1]
            f_for, f_opp = (mk_for / lam_for) ** w, (mk_opp / lam_opp) ** w
            lam_for, lam_opp = lam_for * f_for, lam_opp * f_opp
            ratio_att *= f_for ** p.attack_ratio_power
            opp_shots *= f_opp
        f90 = self.exp_min / 90
        p0, e_half = _pois_cs_and_gc(lam_opp)
        c = {"appearance": sc["long_play"] * self.p60 + sc["short_play"] * self.p_sub,
             "goals": sc["goals_scored"][key] * self.g90 * f90 * ratio_att,
             "assists": sc["assists"] * self.a90 * f90 * ratio_att,
             "clean_sheet": sc["clean_sheets"][key] * self.p60 * p0,
             "goals_conceded": sc["goals_conceded"][key] * e_half * f90,
             "saves": 0.0,
             "bonus": self.bonus90 * f90 * (0.5 + 0.5 * ratio_att),
             "defensive_actions": sc["defensive_contribution"][key] * self.dc * self.p60,
             "cards": sc["yellow_cards"] * self.yel90 * f90 + sc["red_cards"] * 0.012 * f90}
        if pos == 1:
            c["saves"] = sc["saves"] * self.saves90 * f90 * opp_shots / 3
        c["_inputs"] = {"team_xg": lam_for, "opp_xg": lam_opp, "p_clean_sheet": p0, "p_start": self.p60, "exp_minutes": self.exp_min,
                        "ratio_att": ratio_att, "opp_shots": opp_shots, "market": bool(price)}
        return c

    def fixture_points(self, ctx: Context, pos: int, team: int, opp: int, home: bool, k: int | None = None) -> float:
        return sum(v for n, v in self.fixture_components(ctx, pos, team, opp, home, k).items() if n != "_inputs")


def stand_in_keepers(ctx: Context) -> dict[int, float]:
    """{backup keeper id: chance they start the next gameweek because the usual keeper is flagged out}.

    Past minutes say a backup never plays, which is wrong the week the first choice is suspended or injured.
    "Usual" = most minutes over the last three gameweeks; the stand-in is the fit team-mate who has played most."""
    keepers: dict[int, list[dict]] = {}
    for e in ctx.players.values():
        if e["element_type"] == 1:
            keepers.setdefault(e["team"], []).append(e)

    def recent(e):
        return sum(r["minutes"] for r in ctx.rows.get(e["id"], []) if r["round"] >= ctx.as_of - 3)

    out = {}
    for squad in keepers.values():
        first = max(squad, key=recent)
        missing = 1.0 - availability_factors(first, 0)[0]
        fit = [e for e in squad if e is not first and availability_factors(e, 0)[0] >= 1.0]
        if recent(first) and missing > 0 and fit:
            best = max(fit, key=lambda e: (recent(e), e.get("minutes") or 0, e.get("now_cost") or 0))
            out[best["id"]] = missing
    return out


def as_stand_in(pm: "PlayerModel", share: float) -> "PlayerModel":
    """A copy of `pm` for the week they are expected to deputise."""
    q = copy.copy(pm)
    q.p60 = max(pm.p60, share * 0.95 + (1 - share) * pm.p60)
    q.p_sub = pm.p_sub * (1 - share)
    q.exp_min = share * 90 + (1 - share) * pm.exp_min
    return q


COVER_CAP = 1.12        # the most a player's own minutes grow because team-mates are out


def cover(ctx: Context) -> dict[int, "PlayerModel"]:
    """{player id: model} for outfield players expected to play more next gameweek because team-mates are flagged out.

    Ten outfield places are always filled (900 minutes), but past minutes still give the absent players' time to nobody.
    GW14-17, with the flags saved before each deadline: clubs added up to 827 minutes against 894 played, and sharing out the
    gap cut the squared error in all four weeks, mostly for players projected 1-4 points. No gain two gameweeks ahead."""
    clubs: dict[int, list[tuple[PlayerModel, float, int]]] = {}
    for pid, e in ctx.players.items():
        if e["element_type"] != 1 and pid in ctx.rows:
            clubs.setdefault(e["team"], []).append((PlayerModel(ctx, pid), availability_factors(e, 0)[0], pid))
    out = {}
    for squad in clubs.values():
        if all(av >= 1 for _, av, _ in squad):
            continue
        short = 900 / max(sum(pm.exp_min * av for pm, av, _ in squad), 1)
        for pm, av, pid in squad:
            f = min(short, COVER_CAP, 90 / max(pm.exp_min, 1), 1 / max(pm.p60 + pm.p_sub, 0.01))
            if av > 0 and f > 1:
                q = copy.copy(pm)
                q.p60, q.p_sub, q.exp_min = pm.p60 * f, pm.p_sub * f, pm.exp_min * f
                out[pid] = q
    return out


def next_models(ctx: Context) -> dict[int, "PlayerModel"]:
    """Players whose role next gameweek differs from their recent one because of team news: deputy keepers and cover for absentees."""
    return {**cover(ctx), **{pid: as_stand_in(PlayerModel(ctx, pid), share) for pid, share in stand_in_keepers(ctx).items()}}


_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def ban_ends(el: dict, near: date) -> date | None:
    """The day a suspended player can play again, from FPL's "Suspended until 2 Jan" (no year given: the one closest to `near`)."""
    m = re.search(r"until (\d{1,2}) ([A-Za-z]{3})", el.get("news") or "") if el.get("status") == "s" else None
    if not m or m[2].lower() not in _MONTHS:
        return None
    try:
        return min((date(y, _MONTHS.index(m[2].lower()) + 1, int(m[1])) for y in (near.year - 1, near.year, near.year + 1)),
                   key=lambda d: abs((d - near).days))
    except ValueError:
        return None


def kickoff_days(fixtures: list[dict], gws) -> dict[tuple[int, int], date]:
    """{(team, gameweek): day of that team's first match in it}."""
    out: dict[tuple[int, int], date] = {}
    for f in fixtures:
        if f.get("event") in gws and f.get("kickoff_time"):
            day = date.fromisoformat(f["kickoff_time"][:10])
            for t in (f["team_h"], f["team_a"]):
                out[t, f["event"]] = min(day, out.get((t, f["event"]), day))
    return out


def availability_factors(el: dict, k: int, day: date | None = None) -> tuple[float, str]:
    """Chance a player is available in the k-th GW ahead (k=0 is the next GW), from FPL news flags. `day`: when his team plays.

    A ban with a date is certain either way: out before it, free from that day on (GW14-17: none of 10 played before, 9 of 10 on it)."""
    chance = el.get("chance_of_playing_next_round")
    status = el.get("status", "a")
    news = el.get("news") or ""
    if status == "u" or status == "n":
        return 0.0, news or "unavailable"
    if k > 0 and day and (back := ban_ends(el, day)):
        return (1.0 if day >= back else 0.0), news
    if chance is not None:
        c = chance / 100
        return (c if k == 0 else min(1.0, c + (1 - c) * min(1.0, 0.34 * k))), news
    if status in ("i", "s"):
        return (0.0 if k < (1 if status == "s" else 2) else 0.5 if status == "i" and k < 4 else 1.0), news or f"status {status}"
    return 1.0, ""


def explain(boot, fixtures, summaries, as_of: int, pid: int, gw: int, params: Params | None = None) -> dict:
    """Why a player projects what he does in one gameweek: points by source plus the inputs behind them."""
    ctx = Context(boot, fixtures, summaries, as_of, params or Params())
    el = ctx.players[pid]
    teams = {t["id"]: t["short_name"] for t in boot["teams"]}
    pm = PlayerModel(ctx, pid)
    k = max(gw - as_of, 0)
    av, note = availability_factors(el, k, kickoff_days(fixtures, {gw}).get((el["team"], gw)))
    if gw == as_of:
        pm = next_models(ctx).get(pid, pm)
    out = []
    for f in fixtures:
        if f.get("event") != gw or el["team"] not in (f["team_h"], f["team_a"]):
            continue
        home = f["team_h"] == el["team"]
        opp = f["team_a"] if home else f["team_h"]
        c = pm.fixture_components(ctx, el["element_type"], el["team"], opp, home, k)
        inp = c.pop("_inputs")
        out.append({"opp": teams[opp], "home": home, "points": {n: round(v * av, 2) for n, v in c.items()},
                    "total": round(sum(c.values()) * av, 2),
                    "inputs": {"team_xg": round(inp["team_xg"], 2), "opp_xg": round(inp["opp_xg"], 2),
                               "p_clean_sheet": round(inp["p_clean_sheet"], 3), "p_start": round(inp["p_start"], 2),
                               "exp_minutes": round(inp["exp_minutes"]), "available": round(av, 2),
                               "opp_missing": round(ctx.missing.get(opp, 0.0), 3),
                               "opp_attack": round(ctx.att.get(opp, 1.0), 2), "own_defence": round(ctx.dfn.get(el["team"], 1.0), 2),
                               "opp_form": None}})
    return {"id": pid, "name": el["web_name"], "gw": gw, "news": note, "fixtures": out}


def predict(boot: dict, fixtures: list[dict], summaries: dict, gws: list[int], as_of: int,
            params: Params | None = None, use_news: bool = True, only: set[int] | None = None,
            dist_gws: int = 0) -> dict[int, PlayerScore]:
    params = params or Params()
    ctx = Context(boot, fixtures, summaries, as_of, params)
    fx_by_gw: dict[int, dict[int, list[tuple[int, bool]]]] = {g: {} for g in gws}
    for f in fixtures:
        g = f.get("event")
        if g in fx_by_gw:
            fx_by_gw[g].setdefault(f["team_h"], []).append((f["team_a"], True))
            fx_by_gw[g].setdefault(f["team_a"], []).append((f["team_h"], False))
    changed = next_models(ctx) if use_news and as_of in gws else {}
    days = kickoff_days(fixtures, set(gws)) if use_news else {}
    out: dict[int, PlayerScore] = {}
    for pid, el in ctx.players.items():
        if only is not None and pid not in only:
            continue
        usual = PlayerModel(ctx, pid)
        by_gw, p_first, note, haul, sdev = {}, 1.0, "", {}, {}
        start = usual.p60
        for k, g in enumerate(gws):
            pm = usual
            if g == as_of and pid in changed:
                pm = changed[pid]
                start = pm.p60
            fl = fx_by_gw[g].get(el["team"], [])
            pts = sum(pm.fixture_points(ctx, el["element_type"], el["team"], opp, home, k) for opp, home in fl)
            av = 1.0
            if use_news:
                av, nt = availability_factors(el, k, days.get((el["team"], g)))
                pts *= av
                if k == 0:
                    p_first, note = av, nt
            by_gw[g] = round(pts, 3)
            if k < dist_gws and fl:
                from . import dist
                pos = el["element_type"]
                pmf = dist.with_availability(dist.combine([
                    dist.fixture_pmf(pm, (c := pm.fixture_components(ctx, pos, el["team"], opp, home, k)), pos, POS_KEY[pos], ctx.sc)
                    for opp, home in fl]), av)
                sm = dist.summary(pmf)
                haul[g], sdev[g] = round(sm["haul"], 4), round(sm["sd"], 2)
        tot = round(sum(by_gw.values()), 3)
        ngames = sum(1 for g in gws if fx_by_gw[g].get(el["team"]))
        out[pid] = PlayerScore(tot, by_gw, p_first, round(start, 2), round(tot / max(ngames, 1), 2), note, haul, sdev)
    return out

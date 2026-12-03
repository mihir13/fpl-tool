"""Rank layer: turns "expected points" into "expected overall rank".

The goal is the highest final overall rank, not the most points in isolation, so every recommendation is judged by what it
does to rank. Four ingredients, all from data we already have:

  field      how the 11M managers are spread out. Mean total = sum of the gameweek averages; the spread is calibrated from
             your own total and rank (a normal curve through that point). From it: how many ranks one point is worth *at
             your rank* (about 27k now), and the expected rank for any total.
  ownership  selected_by_percent. The field's expected score is what the average manager's squad is expected to score;
             your edge is your projected points minus that. A transfer changes your points, never the field's, so in
             expectation only your own projected points matter (ownership does not change a squad's *expected* edge).
  variance   what ownership does change is risk. Your points relative to the field vary with every player where you and
             the field disagree: owning a 2% player (differential) or missing a 40% player (hole in the template) both add
             variance. Per-player variance is fitted from the backtest: var = 1.85 + 2.49 x projected points.
  utility    expected final rank = N x (1 - Phi((total + expected edge - field mean) / sqrt(spread^2 + extra variance))).
             Variance only matters through the denominator, so it is a small tie-breaker unless you are chasing a rank far
             from where you are; points dominate, and a -4 hit is priced in ranks.
"""
from __future__ import annotations

import math

import numpy as np
from statistics import NormalDist

ND = NormalDist()
VAR_A, VAR_B = 1.85, 2.49          # per-player per-gameweek variance of points = A + B * expected points (backtest fit)
START_SHARE = 0.85                 # share of a manager's owners who have the player in their XI
FALLBACK_SD = 62.0


def own(boot) -> dict[int, float]:
    return {e["id"]: float(e.get("selected_by_percent") or 0) / 100 for e in boot["elements"]}


class Field:
    def __init__(self, boot, hist_rows: list[dict]):
        self.N = int(boot.get("total_players") or 10_000_000)
        fin = [e for e in boot["events"] if e.get("finished") and e.get("average_entry_score")]
        self.mean = float(sum(e["average_entry_score"] for e in fin))
        self.avgs = [float(e["average_entry_score"]) for e in fin][-5:] or [50.0]
        last = hist_rows[-1] if hist_rows else None
        self.total = float(last["total_points"]) if last else 0.0
        rank = (last or {}).get("overall_rank")
        self.rank = int(rank) if rank else None
        # live GW rows carry a partial total; use the last finished GW so total and rank belong together
        done = {e["id"] for e in fin}
        fr = [r for r in hist_rows if r["event"] in done]
        if fr:
            self.total, self.rank = float(fr[-1]["total_points"]), int(fr[-1]["overall_rank"] or 0) or None
            self.mean = float(sum(e["average_entry_score"] for e in fin if e["id"] <= fr[-1]["event"]))
        self.z = ND.inv_cdf(min(max(1 - self.rank / self.N, 1e-6), 1 - 1e-6)) if self.rank else 0.0
        self.sd = (self.total - self.mean) / self.z if self.z > 0.2 and self.total > self.mean else FALLBACK_SD
        self.sd = max(20.0, min(self.sd, 200.0))

    def rank_at(self, total: float, extra_var: float = 0.0) -> float:
        return self.N * (1 - ND.cdf((total - self.mean) / math.sqrt(self.sd ** 2 + extra_var)))

    @property
    def ranks_per_point(self) -> float:
        """Ranks gained by one more point, at the current rank."""
        z = (self.total - self.mean) / self.sd
        return self.N * ND.pdf(z) / self.sd


def field_scale(boot, summaries: dict, fin_gws: list[int]) -> float:
    """avg-manager points per (ownership-weighted points) so Σ own x pts maps onto a real average score."""
    o = own(boot)
    num = den = 0.0
    avg = {e["id"]: float(e.get("average_entry_score") or 0) for e in boot["events"]}
    for g in fin_gws[-5:]:
        s = 0.0
        for pid, sm in summaries.items():
            pid = int(pid)
            if o.get(pid):
                s += o[pid] * sum(r["total_points"] for r in sm.get("history", []) if r["round"] == g)
        if s > 0 and avg.get(g):
            num += avg[g]; den += s
    return num / den if den else 0.85


def effective_ownership(boot, scores: dict, gw: int) -> dict[int, float]:
    """Average multiplier the field has on each player: starters x ownership plus a captaincy share that follows form."""
    o = own(boot)
    w = {pid: o[pid] * max(scores[pid].by_gw.get(gw, 0.0), 0.0) ** 4 for pid in o if pid in scores}
    tot = sum(w.values()) or 1.0
    return {pid: START_SHARE * o[pid] + w.get(pid, 0.0) / tot for pid in o}


def relative_variance(boot, scores: dict, picks: list[int], gws: list[int], chip: str | None = None) -> float:
    """Variance of (your points - the field's points) over gws: players where you and the field disagree carry risk."""
    from .pitch import best_xi
    players = {e["id"]: e for e in boot["elements"]}
    ids = [pid for pid in players if pid in scores]
    total = 0.0
    for g in gws:
        e = effective_ownership(boot, scores, g)
        pool = [{"id": p, "pos": players[p]["element_type"], "xp": scores[p].by_gw.get(g, 0.0)} for p in picks]
        xi, bench = best_xi(pool)
        w = {p["id"]: 1.0 for p in xi}
        cap = max(xi, key=lambda p: p["xp"])["id"] if xi else None
        if cap is not None:
            w[cap] = 3.0 if chip == "3xc" else 2.0
        if chip == "bboost":
            for p in bench:
                w[p["id"]] = 1.0
        for pid in ids:
            v = VAR_A + VAR_B * max(scores[pid].by_gw.get(g, 0.0), 0.0)
            total += (w.get(pid, 0.0) - e.get(pid, 0.0)) ** 2 * v
    return total


def diagnostics(boot, scores, squad_ids: list[int], field: Field, gws: list[int], scale: float, summaries=None) -> dict:
    """What the backend 'sees' about your position: edge over the field, risk, template holes and differentials."""
    from .pitch import best_xi, lineup_xp
    players = {e["id"]: e for e in boot["elements"]}
    o = own(boot)
    rows, edge_total = [], 0.0
    for g in gws:
        mine = lineup_xp([{"pos": players[p]["element_type"], "xp": scores[p].by_gw.get(g, 0.0)} for p in squad_ids])
        fld = scale * sum(o[p] * scores[p].by_gw.get(g, 0.0) for p in o if p in scores)
        rows.append({"gw": g, "mine": round(mine, 1), "field": round(fld, 1), "edge": round(mine - fld, 1)})
        edge_total += mine - fld
    var = relative_variance(boot, scores, squad_ids, gws)
    mine_set = set(squad_ids)
    h = gws[0]
    e0 = effective_ownership(boot, scores, h)
    holes = sorted(((e0[p] * scores[p].by_gw.get(h, 0.0), p) for p in e0 if p not in mine_set and e0[p] > 0.12), reverse=True)[:6]
    diffs = sorted(((scores[p].by_gw.get(h, 0.0) * (1 - o[p]), p) for p in o if p in scores and o[p] < 0.08
                    and players[p].get("status") == "a" and scores[p].p_play > 0.8), reverse=True)[:6]
    nm = lambda p: players[p]["web_name"]
    exp_total = field.total + edge_total
    return {"field": {"players": field.N, "mean_total": round(field.mean), "sd": round(field.sd, 1), "your_total": field.total,
                      "your_rank": field.rank, "percentile": round(100 * (1 - field.rank / field.N), 1) if field.rank else None,
                      "ranks_per_point": round(field.ranks_per_point), "hit_cost_ranks": round(4 * field.ranks_per_point)},
            "edge": rows, "edge_total": round(edge_total, 1), "relative_sd": round(math.sqrt(var), 1),
            "expected_rank_if_edge_holds": round(field.rank_at(exp_total, var)),
            "template_holes": [{"name": nm(p), "ownership": round(o[p] * 100, 1), "xp": round(scores[p].by_gw.get(h, 0), 1)} for _, p in holes],
            "differentials": [{"name": nm(p), "ownership": round(o[p] * 100, 1), "xp": round(scores[p].by_gw.get(h, 0), 1)} for _, p in diffs]}


_SCALE: dict = {}


def context(boot, summaries, client, team_id) -> Field:
    hist = (client.history(team_id) or {}).get("current", [])
    return Field(boot, hist)


def cached_scale(boot, summaries) -> float:
    fin = [e["id"] for e in boot["events"] if e.get("finished")]
    key = (fin[-1] if fin else 0)
    if key not in _SCALE:
        try:
            _SCALE[key] = field_scale(boot, summaries, fin)
        except Exception:
            _SCALE[key] = 0.85
    return _SCALE[key]


def captain_options(boot, scores, squad_ids, field: Field, gw: int, edge_total: float, var: float, n: int = 4) -> list[dict]:
    """Armband candidates by expected final rank: points favour the highest xP, ownership (the field's armband) adds risk."""
    from .pitch import best_xi
    players = {e["id"]: e for e in boot["elements"]}
    e0 = effective_ownership(boot, scores, gw)
    xi, _ = best_xi([{"id": p, "pos": players[p]["element_type"], "xp": scores[p].by_gw.get(gw, 0.0)} for p in squad_ids])
    rows = []
    for p in sorted(xi, key=lambda p: -p["xp"])[:n]:
        v = VAR_A + VAR_B * p["xp"]
        extra = var + ((2 - e0.get(p["id"], 0)) ** 2 - (1 - e0.get(p["id"], 0)) ** 2) * v
        r = field.rank_at(field.total + edge_total + p["xp"], extra)
        rows.append({"name": players[p["id"]]["web_name"], "xp": round(p["xp"], 2),
                     "ownership": round(float(players[p["id"]].get("selected_by_percent") or 0), 1), "rank": round(r)})
    return sorted(rows, key=lambda r: r["rank"])


def annotate(strategies: list[dict], boot, scores, field: Field, picks0: dict, base_val: float, gws: list[int],
             scale: float, gw: int) -> None:
    """Add expected-rank fields to each strategy and sort by them (points decide; variance only breaks near-ties)."""
    o = own(boot)
    fld = scale * sum(o[p] * scores[p].by_gw.get(g, 0.0) for g in gws for p in o if p in scores)
    base_edge = base_val - fld
    ref = None
    for s in strategies:
        ids = (set(picks0) - {m["out"] for m in s["moves"]}) | {m["in"] for m in s["moves"]}
        free_hit = s.get("chip") == "freehit"
        window = [gw] if free_hit else gws
        var = relative_variance(boot, scores, list(ids if s["moves"] else picks0), window, s.get("chip"))
        rk = field.rank_at(field.total + base_edge + s["score"], var)
        s["rank_exp"], s["rel_sd"] = round(rk), round(math.sqrt(var), 1)
        if s["id"] == "roll":
            ref = rk
    for s in strategies:
        s["rank_gain"] = round((ref if ref is not None else s["rank_exp"]) - s["rank_exp"])
    strategies.sort(key=lambda s: (-s["rank_gain"], -s["score"]))

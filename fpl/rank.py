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

from statistics import NormalDist

ND = NormalDist()
VAR_A, VAR_B = 1.85, 2.49          # per-player per-gameweek variance of points = A + B * expected points (backtest fit)
START_SHARE = 0.85                 # share of a manager's owners who have the player in their XI
# Captaincy weights, fitted to 187 randomly sampled managers' picks in GW10-13 of 2026/27.
CAP_OWN, CAP_PRICE, CAP_XP, CAP_DEF = 1.082, 0.233, 2.208, 1.499
CAP_MIN_XP = 0.3
FALLBACK_SD = 62.0
# Calibration (GW4-12, your squads): projected edge over the field averaged +7.8/GW, realised +6.3/GW (ratio 0.81, n=9, noisy).
# Forecast edge is shrunk by this factor; it never changes the order of options, only the expected-rank level.
EDGE_SHRINK = 0.8


def pvar(score, g: int) -> float:
    """Variance of one player's points in gameweek g: from his own distribution when we have it, else the backtest fit."""
    sd = score.sd.get(g) if getattr(score, "sd", None) else None
    return sd * sd if sd else VAR_A + VAR_B * max(score.by_gw.get(g, 0.0), 0.0)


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


def captain_shares(boot, scores: dict, gw: int) -> dict[int, float]:
    """Share of managers captaining each player: ownership, price and this week's projection (CAP_* weights)."""
    o = own(boot)
    w = {}
    for e in boot["elements"]:
        pid = e["id"]
        xp = scores[pid].by_gw.get(gw, 0.0) if pid in scores else 0.0
        if o[pid] <= 0 or xp <= CAP_MIN_XP:
            continue
        w[pid] = math.exp(CAP_OWN * math.log(o[pid]) + CAP_PRICE * (e.get("now_cost") or 0) / 10
                          + CAP_XP * math.log(xp) - (CAP_DEF if (e.get("element_type") or 4) <= 2 else 0.0))
    tot = sum(w.values()) or 1.0
    return {pid: v / tot for pid, v in w.items()}


def effective_ownership(boot, scores: dict, gw: int) -> dict[int, float]:
    """Average multiplier the field has on each player: starters x ownership plus their captaincy share."""
    o = own(boot)
    cap = captain_shares(boot, scores, gw)
    return {pid: START_SHARE * o[pid] + cap.get(pid, 0.0) for pid in o}


def relative_variance(boot, scores: dict, picks: list[int], gws: list[int], chip: str | None = None) -> float:
    """Variance of (your points - the field's points) over gws: players where you and the field disagree carry risk."""
    from . import valuation
    players = {e["id"]: e for e in boot["elements"]}
    ids = [pid for pid in players if pid in scores]
    total = 0.0
    for g in gws:
        e = effective_ownership(boot, scores, g)
        w = valuation.lineup(players, scores, picks, g, chip)["weights"]
        for pid in ids:
            v = pvar(scores[pid], g)
            total += (w.get(pid, 0.0) - e.get(pid, 0.0)) ** 2 * v
    return total


def diagnostics(boot, scores, squad_ids: list[int], field: Field, gws: list[int], scale: float, summaries=None) -> dict:
    """What the backend 'sees' about your position: edge over the field, risk, template holes and differentials."""
    from . import valuation
    players = {e["id"]: e for e in boot["elements"]}
    o = own(boot)
    rows, edge_total = [], 0.0
    for g in gws:
        mine = valuation.squad_xp(players, scores, squad_ids, g)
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
    edge_raw = edge_total
    edge_total *= EDGE_SHRINK
    exp_total = field.total + edge_total
    return {"field": {"players": field.N, "mean_total": round(field.mean), "sd": round(field.sd, 1), "your_total": field.total,
                      "your_rank": field.rank, "percentile": round(100 * (1 - field.rank / field.N), 1) if field.rank else None,
                      "ranks_per_point": round(field.ranks_per_point), "hit_cost_ranks": round(4 * field.ranks_per_point)},
            "edge": rows, "edge_total": round(edge_total, 1), "edge_raw": round(edge_raw, 1), "relative_sd": round(math.sqrt(var), 1),
            "expected_rank_if_edge_holds": round(field.rank_at(exp_total, var)),
            "template_holes": [{"name": nm(p), "ownership": round(o[p] * 100, 1), "xp": round(scores[p].by_gw.get(h, 0), 1)} for _, p in holes],
            "differentials": [{"name": nm(p), "ownership": round(o[p] * 100, 1), "xp": round(scores[p].by_gw.get(h, 0), 1),
                               "haul": (getattr(scores[p], "haul", None) or {}).get(h)} for _, p in diffs]}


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
    from . import valuation
    players = {e["id"]: e for e in boot["elements"]}
    e0 = effective_ownership(boot, scores, gw)
    xi = valuation.lineup(players, scores, squad_ids, gw)["xi"]
    rows = []
    for p in sorted(xi, key=lambda p: -p["xp"])[:n]:
        v = pvar(scores[p["id"]], gw)
        extra = var + ((2 - e0.get(p["id"], 0)) ** 2 - (1 - e0.get(p["id"], 0)) ** 2) * v
        r = field.rank_at(field.total + edge_total + p["xp"], extra)
        rows.append({"name": players[p["id"]]["web_name"], "xp": round(p["xp"], 2),
                     "ownership": round(float(players[p["id"]].get("selected_by_percent") or 0), 1),
                     "haul": (getattr(scores[p["id"]], "haul", None) or {}).get(gw), "rank": round(r)})
    return sorted(rows, key=lambda r: r["rank"])


def annotate(strategies: list[dict], boot, scores, field: Field, picks0: dict, base_val: float, gws: list[int],
             scale: float, gw: int, mode_scores: dict | None = None) -> None:
    """Add expected-rank fields to each strategy and sort by them (points decide; variance only breaks near-ties).

    `scores` are the real projections: rank_exp always uses real points ("pts_score" when a risk mode changed the score).
    In a risk mode the order follows the mode's own score ("score"), so a safe list and a punt list can differ."""
    o = own(boot)
    fld = scale * sum(o[p] * scores[p].by_gw.get(g, 0.0) for g in gws for p in o if p in scores)
    base_edge = EDGE_SHRINK * (base_val - fld)
    ref = ref_mode = None
    for s in strategies:
        ids = (set(picks0) - {m["out"] for m in s["moves"]}) | {m["in"] for m in s["moves"]}
        if s.get("chip") == "freehit":   # the new squad plays one week, then your own squad is back: same window as every other option
            var = (relative_variance(boot, scores, list(ids), [gw], "freehit")
                   + relative_variance(boot, scores, list(picks0), [g for g in gws if g != gw]))
        elif s.get("chip") in ("bboost", "3xc"):     # the chip changes the weights in its own week only
            held = list(ids if s["moves"] else picks0)
            var = (relative_variance(boot, scores, held, [gw], s["chip"])
                   + relative_variance(boot, scores, held, [g for g in gws if g != gw]))
        else:
            var = relative_variance(boot, scores, list(ids if s["moves"] else picks0), gws, s.get("chip"))
        pts = s.get("pts_score", s["score"])
        rk = field.rank_at(field.total + base_edge + pts, var)
        mk = field.rank_at(field.total + base_edge + s["score"], var)
        s["rank_exp"], s["rel_sd"], s["_mode_rank"] = round(rk), round(math.sqrt(var), 1), mk
        if s["id"] == "roll":
            ref = rk
            ref_mode = mk
    for s in strategies:
        s["rank_gain"] = round((ref if ref is not None else s["rank_exp"]) - s["rank_exp"])
        s["mode_gain"] = round((ref_mode if ref_mode is not None else s["_mode_rank"]) - s["_mode_rank"])
        s.pop("_mode_rank")
    strategies.sort(key=lambda s: (-s["mode_gain"], -s["score"]))


# ---- risk modes ---------------------------------------------------------------------------------------------------
# A mode is a price on variance versus the field. Owning player i changes your relative sd by about (1 - e_i) * sd_i; not owning
# him leaves you exposed by e_i * sd_i. The difference, (1 - 2 e_i) * sd_i, is positive for differentials and negative for template
# players, so one linear term per player turns "how much risk do I want" into a score the optimiser and strategy search can use:
#     adjusted xP = xP + gamma * (1 - 2 e_i) * sd_i
# gamma < 0 pulls the squad toward the template (safe), gamma > 0 toward differentials (punt). Balanced leaves points alone.
GAMMA = {"safe": -0.15, "balanced": 0.0, "differential": 0.12, "punt": 0.30}
MODES = list(GAMMA)


def risk_adjust(boot, scores: dict, mode: str, gws: list[int], ref: dict | None = None) -> dict:
    """Copy of scores whose by_gw carries the mode's risk term (all other fields untouched).
    ref (tiers.reference): what the top managers hold. The 'template' a mode copies or avoids is then a blend of overall effective
    ownership and the top tier's holdings, weighted by how well the sample supports it (ref['weight'])."""
    from dataclasses import replace
    g = GAMMA[mode]
    if not g:
        return scores
    eo = {w: effective_ownership(boot, scores, w) for w in gws}
    if ref and ref.get("weight"):
        k, top = ref["weight"], ref["own"]
        eo = {w: {pid: (1 - k) * e.get(pid, 0.0) + k * top.get(pid, 0.0) for pid in scores} for w, e in eo.items()}
    out = {}
    for pid, sc in scores.items():
        by = dict(sc.by_gw)
        for w in gws:
            if w in by and by[w] > 0:
                sd = math.sqrt(pvar(sc, w))
                by[w] = by[w] + g * (1 - 2 * min(eo[w].get(pid, 0.0), 0.95)) * sd
        out[pid] = replace(sc, by_gw=by)
    return out

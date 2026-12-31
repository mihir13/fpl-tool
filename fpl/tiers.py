"""Top-manager reference: what the best FPL managers actually hold. LiveFPL's figures (livefpl.py) come first; our own sample of
real squads (scripts/sample_rivals.py) is the backup, and still supplies the history of when the top 10k played their chips.

The sample is stratified: elite bands come from the overall-league standings pages (ranks 1-1,000, 1,001-5,000, 5,001-10,000, a few
managers from each), the rest from randomly drawn managers. Each sampled manager is weighted by how many managers he stands for, so
"top 10k" and "top 100k" ownership are estimates for those tiers, not just for the sampled people. The result always carries its
effective sample size: with ~100 managers in a tier, ownership is good to about +-5 points, so read it as "most of the top 10k own X",
not as a precise percentage.
"""
from __future__ import annotations

import json
import math

from . import config, livefpl

LIVEFPL_N_EFF = 1000      # LiveFPL does not say how many it reads; treated as plenty (full trust), never quoted to the user
TIERS = (1_000, 10_000)
BANDS = {"A": 1_000, "B": 4_000, "C": 5_000}       # managers each band stands for (ranks 1-1000, 1001-5000, 5001-10000)
ELITE_END = 10_000
_CACHE: dict = {}


def load():
    p = config.DATA_DIR / "rivals" / "sample.json"
    if not p.exists():
        return None
    key = p.stat().st_mtime
    if _CACHE.get("k") != key:
        _CACHE.update(k=key, v=json.loads(p.read_text()))
    return _CACHE["v"]


def _weights(s: dict, n_total: int) -> list[tuple[dict, float]]:
    """(entry, weight) for every sampled manager that has a squad. Weight = how many managers he represents."""
    out = []
    top = [e for e in s["top"] if e.get("sq") and (e.get("rank") or 10**9) <= ELITE_END]      # earlier runs sampled deeper; keep what the bands cover
    n_t = {t: sum(1 for e in top if e["tier"] == t) for t in BANDS}
    for e in top:
        if n_t[e["tier"]]:
            out.append((e, BANDS[e["tier"]] / n_t[e["tier"]]))
    rest = [e for e in s["random"] if (e.get("rank") or 0) > ELITE_END]
    if rest:
        w = (n_total - ELITE_END) / len(rest)
        out += [(e, w) for e in rest if e.get("sq")]
    return out


def tier_ownership(s: dict, n_total: int, cutoff: int, gw: int | None = None) -> dict | None:
    """{'n', 'n_eff', 'own': {pid: share holding him}, 'eo': {pid: effective ownership (captain counts 2, bench 0)}, 'cap': {pid: share captaining}}"""
    gw = gw or (max(s["gws"]) if s.get("gws") else None)
    rows = []
    for e, w in _weights(s, n_total):
        if (e.get("rank") or 10**9) <= cutoff and str(gw) in e["sq"] and e["sq"][str(gw)]["p"]:
            rows.append((e["sq"][str(gw)], w))
    if len(rows) < 8:
        return None
    tw = sum(w for _, w in rows)
    own: dict[int, float] = {}
    eo: dict[int, float] = {}
    cap: dict[int, float] = {}
    start: dict[int, float] = {}
    for sq, w in rows:
        for pid, mult, is_cap in sq["p"]:
            if mult > 0:
                start[pid] = start.get(pid, 0.0) + w
            own[pid] = own.get(pid, 0.0) + w
            eo[pid] = eo.get(pid, 0.0) + w * mult
            if is_cap:
                cap[pid] = cap.get(pid, 0.0) + w
    n_eff = tw * tw / sum(w * w for _, w in rows)
    return {"n": len(rows), "n_eff": round(n_eff, 1), "gw": gw, "own": {k: v / tw for k, v in own.items()},
            "start": {k: v / tw for k, v in start.items()},
            "eo": {k: v / tw for k, v in eo.items()}, "cap": {k: v / tw for k, v in cap.items()}}


def holdings(boot, cutoff: int = 10_000) -> dict | None:
    """The latest picture of a tier, in tier_ownership's shape plus 'source' and 'at': LiveFPL's unless our own sample is
    for a later gameweek. LiveFPL publishes captaincy and effective ownership for the top 10k only."""
    s = load()
    mine = tier_ownership(s, int(boot.get("total_players") or 10**7), cutoff) if s else None
    live = livefpl.latest()
    if live and cutoff in live["own"] and (not mine or live["gw"] >= mine["gw"]):
        full = cutoff == 10_000
        return {"n": None, "n_eff": LIVEFPL_N_EFF, "gw": live["gw"], "own": live["own"][cutoff], "eo": live["eo"] if full else {},
                "cap": live["cap"] if full else {}, "start": {}, "source": "livefpl", "at": live["at"],
                "chips": live.get("chips") if full else None}
    return {**mine, "source": "sample", "at": None, "chips": None} if mine else None


def compare(boot, scores, squad_ids: list[int], to: dict, overall: dict[int, float], gw: int, n: int = 6) -> dict:
    """Where your squad differs from what a tier holds."""
    players = {e["id"]: e for e in boot["elements"]}
    own, cap = to["own"], to["cap"]
    nm = lambda p: players[p]["web_name"]
    row = lambda p: {"id": p, "name": nm(p), "pos": players[p]["element_type"], "tier": round(own.get(p, 0.0) * 100), "overall": round(overall.get(p, 0.0) * 100),
                     "xp": round(scores[p].by_gw.get(gw, 0.0), 1) if p in scores else None}
    mine = set(squad_ids)
    missing = sorted((p for p in own if p not in mine and own[p] >= 0.15), key=lambda p: -own[p])[:n]
    odd = sorted((p for p in mine), key=lambda p: own.get(p, 0.0))[:n]
    template = sorted(own, key=lambda p: -own[p])[:15]
    overlap = sum(own.get(p, 0.0) for p in mine) / 15
    caps = sorted(cap, key=lambda p: -cap[p])[:4]
    return {"n": to["n"], "n_eff": to["n_eff"], "gw": to["gw"], "match": round(overlap * 100),
            "you_lack": [row(p) for p in missing], "you_hold_they_dont": [row(p) for p in odd if own.get(p, 0.0) < 0.15],
            "template": [row(p) for p in template], "captains": [{**row(p), "share": round(cap[p] * 100)} for p in caps],
            "source": to.get("source", "sample"), "at": to.get("at"), "chips": to.get("chips"),
            "stderr": None if to.get("source") == "livefpl" else round(100 * math.sqrt(0.25 / max(to["n_eff"], 1)))}


def reference(boot, cutoff: int = 10_000) -> dict | None:
    """Top-tier holdings for the risk modes: {'own': {pid: share}, 'n_eff', 'weight'} or None if there is no sample.
    weight = how far to trust it over overall ownership: 0 with no sample, rising with the effective sample size, capped at 0.7."""
    t = holdings(boot, cutoff)
    if not t:
        return None
    return {"own": t["own"], "n_eff": t["n_eff"], "weight": round(min(0.7, t["n_eff"] / 100), 2), "cutoff": cutoff}


# ---- crowd signal: where the top managers are moving, as a nudge on projected points ---------------------------------------------
# Backtest on the sampled squads (GW7-13), using only what is known BEFORE a deadline (last week's squads):
#   - how many top-10k managers HOLD a player predicts nothing beyond overall ownership (coefficient negative or ~0 in 5 of 7 weeks);
#   - how much that holding just MOVED (net buys over the last gameweek) is positive in all 7 weeks: +4.9 points per unit of share
#     change on average (single weeks are noisy, t <= 1.9). It may partly be momentum the projection already sees in recent form.
# (An earlier version used the same-week squads, +0.033 points per percentage point; those are only visible after the deadline, so
# they cannot be used to decide anything. They are not used.) Only a fraction of the flow effect is trusted and it fades over the horizon.
#
# OFF since GW18. The managers behind that backtest were chosen for being in the top 10k at GW13, so their GW7-13 moves were bound to
# look clever. On LiveFPL's live readings (GW15-17) a move predicts nothing (-2.4 +- 2.4 points per unit of share) and the nudge made
# the error worse in two of three weeks. Only test it again on ownership saved before each deadline.
CROWD_COEF = 4.9        # points per unit change in top-10k ownership over the last gameweek
CROWD_SHRINK = 0.0      # how much of it to trust on top of the model's own projection (0 = off; was 0.4)
CROWD_DECAY = 0.85      # per gameweek ahead


def crowd_adjust(boot, scores: dict, gws: list[int]) -> tuple[dict, dict | None]:
    """(scores with the crowd nudge added to by_gw, info) - or (scores, None) when it is off or there is no sample."""
    from dataclasses import replace
    if not scores or not CROWD_SHRINK:
        return scores, None
    fl = flow(boot)
    if not fl or not fl["d1"]:
        return scores, None
    trust = min(1.0, fl["n_eff"] / 100)
    first = gws[0] if gws else 0
    out = {}
    for pid, sc in scores.items():
        k = CROWD_COEF * CROWD_SHRINK * trust * fl["d1"].get(pid, 0.0) * min(1.0, sc.p_play)
        out[pid] = replace(sc, by_gw={g: v + k * CROWD_DECAY ** (g - first) for g, v in sc.by_gw.items()}) if abs(k) > 1e-9 else sc
    return out, {"n_eff": fl["n_eff"], "trust": round(trust, 2), "coef": CROWD_COEF, "shrink": CROWD_SHRINK, "gw": fl["gw"]}


def chip_usage() -> dict | None:
    """How the sampled top-10k managers used their chips: share who played each, and how many in each gameweek."""
    s = load()
    if not s:
        return None
    top = [e for e in s["top"] if e.get("sq") and (e.get("rank") or 10**9) <= ELITE_END]
    if not top:
        return None
    by: dict[str, dict[int, int]] = {}
    used: dict[str, int] = {}
    for e in top:
        seen = set()
        for g, v in e["sq"].items():
            c = v.get("chip")
            if c:
                by.setdefault(c, {})[int(g)] = by.setdefault(c, {}).get(int(g), 0) + 1
                seen.add(c)
        for c in seen:
            used[c] = used.get(c, 0) + 1
    gws = sorted(int(g) for g in s.get("gws", []))
    return {"n": len(top), "gws": [gws[0], gws[-1]] if gws else None,
            "chips": {c: {"share": round(used.get(c, 0) / len(top), 2), "by_gw": dict(sorted(by.get(c, {}).items()))} for c in ("wildcard", "freehit", "bboost", "3xc")}}


# ---- transfer flow: where the top managers are moving this week ------------------------------------------------------------
def flow(boot, cutoff: int = 10_000) -> dict | None:
    """Top-tier ownership now and how it moved: {'gw', 'own': {pid: share}, 'd1': {pid: change since the previous GW}, 'd3': {... since 3 GWs ago}}.
    A change is only ever measured within one source (two sources differ by more than a week's movement): LiveFPL when we
    saved both gameweeks, else our own sample if it covers them, else nothing. n_eff describes the source of d1."""
    now = holdings(boot, cutoff)
    if not now:
        return None
    g, s, n_total = now["gw"], load(), int(boot.get("total_players") or 10**7)

    def delta(back):
        if now["source"] == "livefpl":
            old = livefpl.snapshot(g - back)
            if old:
                new = now["own"]
                return {p: new.get(p, 0.0) - old["own"][cutoff].get(p, 0.0) for p in set(new) | set(old["own"][cutoff])}, "livefpl", LIVEFPL_N_EFF
        if s and g in s.get("gws", []) and g - back in s["gws"]:
            a, b = tier_ownership(s, n_total, cutoff, g), tier_ownership(s, n_total, cutoff, g - back)
            if a and b:
                return {p: a["own"].get(p, 0.0) - b["own"].get(p, 0.0) for p in set(a["own"]) | set(b["own"])}, "sample", a["n_eff"]
        return {}, None, now["n_eff"]

    d1, src, n_eff = delta(1)
    return {"gw": g, "n_eff": n_eff, "own": now["own"], "cap": now["cap"], "d1": d1, "d3": delta(3)[0], "source": now["source"], "d1_source": src}


def flow_lists(boot, fl: dict, mine: list[int], n: int = 6) -> dict:
    """Biggest net buys and sells of the top tier over the last gameweek, flagged by whether you hold the player."""
    players = {e["id"]: e for e in boot["elements"]}
    teams = {t["id"]: t["short_name"] for t in boot["teams"]}
    have = set(mine)
    row = lambda p: {"id": p, "name": players[p]["web_name"], "team": teams[players[p]["team"]], "own": round(fl["own"].get(p, 0.0) * 100),
                     "d1": round(fl["d1"].get(p, 0.0) * 100), "d3": round(fl["d3"].get(p, 0.0) * 100) if fl["d3"] else None, "you": p in have}
    d = {p: v for p, v in fl["d1"].items() if p in players}
    ups = sorted((p for p, v in d.items() if v >= 0.03), key=lambda p: -d[p])[:n]
    downs = sorted((p for p, v in d.items() if v <= -0.03), key=lambda p: d[p])[:n]
    return {"gw": fl["gw"], "d1_source": fl.get("d1_source"), "source": fl.get("source"), "buys": [row(p) for p in ups], "sells": [row(p) for p in downs]}

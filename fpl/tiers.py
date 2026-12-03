"""Top-manager reference: what the best FPL managers actually hold, from a sample of real squads (scripts/sample_rivals.py).

The sample is stratified: elite bands come from the overall-league standings pages (ranks 1-1,000, 1,001-5,000, 5,001-10,000, a few
managers from each), the rest from randomly drawn managers. Each sampled manager is weighted by how many managers he stands for, so
"top 10k" and "top 100k" ownership are estimates for those tiers, not just for the sampled people. The result always carries its
effective sample size: with ~100 managers in a tier, ownership is good to about +-5 points, so read it as "most of the top 10k own X",
not as a precise percentage.
"""
from __future__ import annotations

import json
import math

from . import config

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
    for sq, w in rows:
        for pid, mult, is_cap in sq["p"]:
            own[pid] = own.get(pid, 0.0) + w
            eo[pid] = eo.get(pid, 0.0) + w * mult
            if is_cap:
                cap[pid] = cap.get(pid, 0.0) + w
    n_eff = tw * tw / sum(w * w for _, w in rows)
    return {"n": len(rows), "n_eff": round(n_eff, 1), "gw": gw, "own": {k: v / tw for k, v in own.items()},
            "eo": {k: v / tw for k, v in eo.items()}, "cap": {k: v / tw for k, v in cap.items()}}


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
            "stderr": round(100 * math.sqrt(0.25 / max(to["n_eff"], 1)))}


def reference(boot, cutoff: int = 10_000) -> dict | None:
    """Top-tier holdings for the risk modes: {'own': {pid: share}, 'n_eff', 'weight'} or None if there is no sample.
    weight = how far to trust it over overall ownership: 0 with no sample, rising with the effective sample size, capped at 0.7."""
    s = load()
    if not s:
        return None
    t = tier_ownership(s, int(boot.get("total_players") or 10**7), cutoff)
    if not t:
        return None
    return {"own": t["own"], "n_eff": t["n_eff"], "weight": round(min(0.7, t["n_eff"] / 100), 2), "cutoff": cutoff}

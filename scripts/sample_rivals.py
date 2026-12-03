"""Sample rival managers across rank tiers and save their squads, so the rank model can use real field data.

Public FPL endpoints only, at the client's polite rate (one request per MIN_INTERVAL). Resumable: progress is saved after every
manager and finished gameweeks are cached forever by the client. Stores no names: just an anonymous id, rank/points and each
gameweek's 15 players, captain and result. Output: DATA_DIR/rivals/sample.json (kept out of git with the rest of data/).

  python -m scripts.sample_rivals            # run (or resume)
  FPL_RIVAL_RANDOM=600 python -m scripts.sample_rivals
"""
from __future__ import annotations

import json
import os
import random
import sys
import time

from fpl import config
from fpl.client import FPLClient, FPLError

OUT = config.DATA_DIR / "rivals" / "sample.json"
N_RANDOM = int(os.getenv("FPL_RIVAL_RANDOM", "0"))     # random managers (for tiers below the top 10k) are off by default: slow, and not needed
PER_PAGE = 2
MAX_RANK_FULL = 1_600_000       # random managers ranked above this get squads for the latest two gameweeks (enough for ownership)
RANK_ALWAYS = 300_000           # ... and everyone ranked above this is kept; the rest only until MAX_FULL_RANDOM
MAX_FULL_RANDOM = 260


def load() -> dict:
    if OUT.exists():
        return json.loads(OUT.read_text())
    return {"top": [], "random": [], "done_pages": [], "tried_ids": [], "gws": []}


def save(s: dict) -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.with_suffix(".tmp").write_text(json.dumps(s))
    OUT.with_suffix(".tmp").replace(OUT)


def squads(c: FPLClient, entry: int, gws: list[int]) -> dict:
    out = {}
    for g in gws:
        try:
            r = c.picks(entry, g)
        except FPLError:
            continue
        eh = r.get("entry_history") or {}
        out[str(g)] = {"p": [[x["element"], x["multiplier"], int(x["is_captain"])] for x in r["picks"]], "chip": r.get("active_chip"),
                       "pts": eh.get("points"), "cost": eh.get("event_transfers_cost"), "rank": eh.get("overall_rank"), "total": eh.get("total_points")}
    return out


def main() -> None:
    c = FPLClient()
    boot = c.bootstrap()
    gws = [e["id"] for e in boot["events"] if e.get("finished") or e.get("is_current")]
    gws = [g for g in gws if g >= 5]
    N = int(boot["total_players"])
    s = load()
    s["gws"] = gws
    rng = random.Random(20261203)
    t0 = time.time()
    # 1. top 10k from the overall league standings (pages of 50): ranks 1-1000 (A), 1001-5000 (B), 5001-10000 (C)
    plan = [(p, "A") for p in rng.sample(range(1, 21), 20)] + [(p, "B") for p in rng.sample(range(21, 101), 20)] + [(p, "C") for p in rng.sample(range(101, 201), 20)]
    for page, tier in plan:
        if page in s["done_pages"]:
            continue
        try:
            rows = c.get(f"leagues-classic/314/standings/?page_standings={page}", ttl=86400)["standings"]["results"]
        except FPLError:
            continue
        for r in rng.sample(rows, min(PER_PAGE, len(rows))):
            s["top"].append({"id": len(s["top"]), "tier": tier, "rank": r["rank"], "total": r["total"], "sq": squads(c, r["entry"], gws)})
        s["done_pages"].append(page)
        save(s)
        print(f"page {page} done; top={len(s['top'])} elapsed {time.time() - t0:.0f}s", flush=True)
    # 2. random managers: representative of the whole field; full squads only for the ones above MAX_RANK_FULL
    full = sum(1 for r in s["random"] if r.get("sq"))
    while len(s["tried_ids"]) < N_RANDOM:
        eid = rng.randint(1, int(N * 1.05))
        if eid in s["tried_ids"]:
            continue
        s["tried_ids"].append(eid)
        try:
            e = c.get(f"entry/{eid}/", ttl=86400)
        except FPLError:
            continue
        rk = e.get("summary_overall_rank")
        if not rk:
            continue
        row = {"id": len(s["random"]), "rank": rk, "total": e.get("summary_overall_points"), "gw_rank": e.get("summary_event_rank")}
        if rk <= RANK_ALWAYS or (rk <= MAX_RANK_FULL and full < MAX_FULL_RANDOM):
            row["sq"] = squads(c, eid, gws[-2:])
            full += 1
        s["random"].append(row)
        if len(s["tried_ids"]) % 20 == 0:
            save(s)
            print(f"random tried {len(s['tried_ids'])} kept {len(s['random'])} full {full} elapsed {time.time() - t0:.0f}s", flush=True)
    save(s)
    print("done", len(s["top"]), len(s["random"]), flush=True)


if __name__ == "__main__":
    sys.exit(main())

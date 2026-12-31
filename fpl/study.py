"""Gameweek review: where your points differ from managers in the top 10k, and what to do about it.

    python -m fpl.study            # does nothing until a new gameweek is final; also saves the forecast for the next one
    python -m fpl.study --show     # print the latest review
    python -m fpl.study --force    # redo the latest final gameweek

Once per gameweek it reads a random sample of managers currently ranked in the top 10k (public FPL pages only, at the client's
polite rate, about half an hour) and breaks the gap to their average down into captain, chips, hits and individual players.
No names or manager ids are saved. Managers are near the top partly through luck, so differences are a lead, not proof.
"""
from __future__ import annotations

import argparse
import json
import logging
import random
import shutil
from datetime import datetime, timezone

import numpy as np

from . import backtest, config, db, model, service, squad as squadmod
from .client import FPLClient, FPLError

log = logging.getLogger(__name__)

SAMPLE = 160
TOP_PAGES = 200            # 50 managers a page: ranks 1 to 10,000
OVERALL = 314              # FPL's overall league
POS = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}


def folder():
    return config.DATA_DIR / "study"


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(path)


def _read(path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


# ---------- collection ----------
def collect(client: FPLClient, gw: int, size: int = SAMPLE) -> dict:
    """Squads for GW1..gw of `size` random top-10k managers. Resumable: saved after every manager."""
    path = folder() / f"panel_gw{gw}.json"
    s = _read(path, {"gw": gw, "m": [], "done": []})
    for page in random.Random(1400 + gw).sample(range(1, TOP_PAGES + 1), size):
        if page in s["done"]:
            continue
        try:
            rows = client.get(f"leagues-classic/{OVERALL}/standings/?page_standings={page}", ttl=86400)["standings"]["results"]
            row = random.Random(page).choice(rows)
            hist = client.history(row["entry"])
            picks = {}
            for g in range(1, gw + 1):
                try:
                    r = client.picks(row["entry"], g)
                except FPLError:
                    continue                                    # joined late
                picks[str(g)] = {"p": [[x["element"], x["multiplier"], int(x["is_captain"])] for x in r["picks"]],
                                 "chip": r.get("active_chip")}
            s["m"].append({"rank": row["rank"], "total": row["total"], "gw": hist["current"], "chips": hist["chips"], "sq": picks})
        except (FPLError, KeyError, IndexError) as e:
            log.warning("skipped a manager: %s", type(e).__name__)
        s["done"].append(page)
        _write(path, s)
    return s


# ---------- analysis ----------
def _points(summaries: dict) -> dict:
    out: dict = {}
    for pid, v in summaries.items():
        for r in v.get("history", []):
            key = (int(pid), r["round"])
            out[key] = out.get(key, 0) + r["total_points"]
    return out


def breakdown(managers: list[dict], pts: dict, positions: dict, gws: list[int]) -> dict:
    """Average over `managers` of where their points came from, per gameweek and per player."""
    gw_rows = {g: {"points": 0.0, "xi": 0.0, "captain": 0.0, "chip": 0.0, "hits": 0.0, "bench": 0.0, "moves": 0.0} for g in gws}
    players: dict = {}
    chips: dict = {}
    for g in gws:
        rows = [m for m in managers if str(g) in m["sq"]]
        if not rows:
            continue
        for m in rows:
            week = m["sq"][str(g)]
            hist = next((h for h in m["gw"] if h["event"] == g), {})
            r = gw_rows[g]
            chip = week.get("chip")
            if chip:
                chips.setdefault(chip, {}).setdefault(g, 0)
                chips[chip][g] += 1 / len(rows)
            r["hits"] += hist.get("event_transfers_cost", 0) / len(rows)
            r["moves"] += (0 if chip in ("wildcard", "freehit") else hist.get("event_transfers", 0)) / len(rows)
            for slot, (el, mult, _) in enumerate(week["p"]):
                p = pts.get((el, g), 0)
                xi = p if mult else 0
                captain = p if mult >= 2 else 0                 # the armband's extra points
                extra = p * max(mult - 2, 0)                    # triple captain's third helping
                if chip == "bboost" and slot >= 11:             # bench boost: bench points belong to the chip
                    extra, xi = extra + p, 0
                r["xi"] += xi / len(rows)
                r["captain"] += captain / len(rows)
                r["chip"] += extra / len(rows)
                r["bench"] += (p if not mult else 0) / len(rows)
                x = players.setdefault(el, {"points": 0.0, "weeks": {}})
                x["points"] += p * mult / len(rows)
                x["weeks"][g] = x["weeks"].get(g, 0.0) + (1 / len(rows) if mult else 0.0)   # share who started him
        r = gw_rows[g]
        r["points"] = r["xi"] + r["captain"] + r["chip"] - r["hits"]
    by_pos = {v: 0.0 for v in POS.values()}
    for g in gws:
        rows = [m for m in managers if str(g) in m["sq"]]
        for m in rows:
            for slot, (el, mult, _) in enumerate(m["sq"][str(g)]["p"]):
                if mult and not (m["sq"][str(g)].get("chip") == "bboost" and slot >= 11):
                    by_pos[POS[positions[el]]] += pts.get((el, g), 0) / len(rows)
    return {"gws": gw_rows, "players": players, "chips": chips, "positions": by_pos}


def compare(boot: dict, summaries: dict, panel: dict, mine: dict, gw: int) -> dict:
    pts = _points(summaries)
    els = {e["id"]: e for e in boot["elements"]}
    teams = {t["id"]: t["short_name"] for t in boot["teams"]}
    positions = {i: e["element_type"] for i, e in els.items()}
    gws = list(range(1, gw + 1))
    top = breakdown(panel["m"], pts, positions, gws)
    me = breakdown([mine], pts, positions, gws)
    parts = ("points", "xi", "captain", "chip", "hits", "bench", "moves")
    totals = {k: {"you": round(sum(me["gws"][g][k] for g in gws), 1), "top": round(sum(top["gws"][g][k] for g in gws), 1)}
              for k in parts}
    # per player: your multiplied points minus theirs. These add up exactly to the points gap before hits.
    diffs = []
    for el in set(top["players"]) | set(me["players"]):
        a, b = me["players"].get(el, {"points": 0.0, "weeks": {}}), top["players"].get(el, {"points": 0.0, "weeks": {}})
        diffs.append({"id": el, "name": els[el]["web_name"], "team": teams[els[el]["team"]], "pos": POS[positions[el]],
                      "diff": round(a["points"] - b["points"], 1),
                      "your_weeks": sum(1 for w in a["weeks"].values() if w > 0),
                      "top_share": round(100 * sum(b["weeks"].values()) / len(gws))})
    diffs.sort(key=lambda d: d["diff"])
    return {"totals": totals, "positions": {p: {"you": round(me["positions"][p], 1), "top": round(top["positions"][p], 1)}
                                           for p in POS.values()},
            "weeks": [{"gw": g, "you": round(me["gws"][g]["points"], 1), "top": round(top["gws"][g]["points"], 1)} for g in gws],
            "cost": diffs[:12], "gained": diffs[::-1][:8],
            "chips": {c: {str(g): round(100 * v) for g, v in sorted(w.items())} for c, w in top["chips"].items()},
            "your_chips": {c["name"]: c["event"] for c in mine["chips"]}}


def foresight(boot, fixtures, summaries, panel: dict, mine: dict, ids: list[int], first: int, gw: int,
              then: dict | None = None) -> list[dict]:
    """For players who cost you points: did the projection, using only earlier gameweeks, already rate them in the weeks
    most of the sample started them and you did not? `rank` is the projected place among players in the same position."""
    positions = {e["id"]: e["element_type"] for e in boot["elements"]}
    pts = _points(summaries)
    found: dict = {i: [] for i in ids}
    for g in range(first, gw + 1):
        rows = [m for m in panel["m"] if str(g) in m["sq"]]
        held = {el for el, mult, _ in mine["sq"].get(str(g), {}).get("p", []) if mult}
        wanted = [i for i in ids if i not in held and rows
                  and sum(any(el == i and mult for el, mult, _ in m["sq"][str(g)]["p"]) for m in rows) >= len(rows) * 0.3]
        if not wanted:
            continue
        seen = (then or {}).get(g)
        pred = model.predict(seen or backtest.blind(boot), fixtures, summaries, [g], g, model.Params(), use_news=bool(seen))
        for i in (i for i in wanted if i in pred):
            better = sum(1 for j, s in pred.items() if positions.get(j) == positions[i] and s.by_gw[g] > pred[i].by_gw[g])
            found[i].append({"gw": g, "projected": round(pred[i].by_gw[g], 1), "rank": better + 1, "actual": pts.get((i, g), 0)})
    els = {e["id"]: e for e in boot["elements"]}
    return [{"name": els[i]["web_name"], "weeks": w, "median_rank": float(np.median([x["rank"] for x in w])),
             "points": sum(x["actual"] for x in w)} for i, w in found.items() if w]


def ownership_gap(boot, fixtures, summaries, panel: dict, my_ids: set[int], gw: int, nxt: int, ready: int) -> dict:
    """Who the sample holds now that you do not (and the reverse), with projections for the next five gameweeks."""
    rows = [m for m in panel["m"] if str(gw) in m["sq"]]
    share: dict = {}
    for m in rows:
        week = m["sq"][str(gw)]
        if week.get("chip") == "freehit" and str(gw - 1) in m["sq"]:
            week = m["sq"][str(gw - 1)]                         # a free hit squad is gone the week after
        for el, _, _ in week["p"]:
            share[el] = share.get(el, 0) + 100 / len(rows)
    ahead = [g for g in range(nxt, nxt + config.HORIZON) if g <= 38]
    pred = model.predict(boot, fixtures, summaries, ahead, nxt, model.Params())
    els = {e["id"]: e for e in boot["elements"]}

    def row(i):
        return {"name": els[i]["web_name"], "pos": POS[els[i]["element_type"]], "price": els[i]["now_cost"] / 10,
                "top_share": round(share.get(i, 0)), "next5": round(pred[i].total, 1) if i in pred else 0.0}

    return {"missing": sorted((row(i) for i, s in share.items() if s >= 25 and i not in my_ids), key=lambda r: -r["top_share"]),
            "yours_alone": sorted((row(i) for i in my_ids if share.get(i, 0) < 15), key=lambda r: r["top_share"])}


# ---------- forecast scoreboard ----------
def save_forecast(boot, fixtures, summaries, ready: int, now: datetime | None = None) -> int | None:
    """Keep what the app projected for the coming gameweek; the last save before the deadline is the one that is scored."""
    event = next((e for e in boot["events"] if e.get("is_next")), None)
    now = now or datetime.now(timezone.utc)
    if not event or datetime.fromisoformat(event["deadline_time"].replace("Z", "+00:00")) <= now:
        return None
    g = event["id"]
    pred = model.predict(boot, fixtures, summaries, [g], g, model.Params())
    _write(folder() / f"forecast_gw{g}.json",
           {"gw": g, "saved": now.isoformat(timespec="seconds"), "ready_gw": ready,
            "xp": {str(i): round(s.by_gw[g], 3) for i, s in pred.items() if s.by_gw[g] > 0}})
    return g


def score_forecast(summaries: dict, gw: int) -> dict | None:
    f = _read(folder() / f"forecast_gw{gw}.json")
    if not f:
        return None
    pts = _points(summaries)
    ids = [int(i) for i in f["xp"] if (int(i), gw) in pts]
    if len(ids) < 50:
        return None
    m = backtest.metrics(np.array([pts[i, gw] for i in ids], float), np.array([f["xp"][str(i)] for i in ids]))
    return {"saved": f["saved"], "players": len(ids), "rmse": round(m["rmse"], 3), "r": round(m["r"], 3),
            "top25_average": round(m["top"], 2)}


# ---------- run ----------
def review(conn, client: FPLClient, panel: dict, team_id: int, gw: int) -> dict:
    boot, fixtures, summaries, ready = service.load_ingested(conn)
    hist = client.history(team_id)
    picks = {}
    for g in range(1, gw + 1):
        try:
            r = client.picks(team_id, g)
        except FPLError:
            continue
        picks[str(g)] = {"p": [[x["element"], x["multiplier"], int(x["is_captain"])] for x in r["picks"]], "chip": r.get("active_chip")}
    mine = {"gw": hist["current"], "chips": hist["chips"], "sq": picks}
    out = {"gw": gw, "made": datetime.now(timezone.utc).isoformat(timespec="seconds"), "managers": len(panel["m"]),
           **compare(boot, summaries, panel, mine, gw)}
    out["foresight"] = foresight(boot, fixtures, summaries, panel, mine, [d["id"] for d in out["cost"]], 5, gw,
                                 backtest.known(conn, boot, range(5, gw + 1)))
    squadmod.OVERRIDES["made"] = db.get_meta(conn, "made")
    now = squadmod.load_squad(client, team_id, boot)
    out["now"] = {"next_gw": now.next_gw,
                  **ownership_gap(boot, fixtures, summaries, panel, {p.element for p in now.picks}, gw, now.next_gw, ready)}
    out["forecast"] = score_forecast(summaries, gw)
    _write(folder() / f"review_gw{gw}.json", out)
    return out


def text(r: dict) -> str:
    t = r["totals"]
    lines = [f"Review after GW{r['gw']}: you against {r['managers']} top-10k managers", ""]
    for k, label in (("points", "Total points"), ("xi", "Starting XI"), ("captain", "Captain extra"), ("chip", "Chips"),
                     ("hits", "Hit costs"), ("bench", "Left on bench"), ("moves", "Transfers made")):
        lines.append(f"{label:16} you {t[k]['you']:>7}   top {t[k]['top']:>7}   difference {t[k]['you'] - t[k]['top']:+.1f}")
    lines += ["", "By position (starting XI): " + ", ".join(f"{p} {v['you'] - v['top']:+.0f}" for p, v in r["positions"].items()),
              "", "By week: " + ", ".join(f"GW{w['gw']} {w['you'] - w['top']:+.0f}" for w in r["weeks"]), "", "Cost you most:"]
    lines += [f"  {d['name']:16} {d['diff']:+6.1f}  you started {d['your_weeks']} wk, top share {d['top_share']}%" for d in r["cost"]]
    lines += ["Gained you most:"] + [f"  {d['name']:16} {d['diff']:+6.1f}  you started {d['your_weeks']} wk, top share {d['top_share']}%"
                                     for d in r["gained"]]
    lines += ["", "Were the misses visible beforehand? (projected place in position, GW5 on, weeks you did not start them)"]
    lines += [f"  {f['name']:16} median place {f['median_rank']:.0f}, {len(f['weeks'])} wk, scored {f['points']}" for f in r["foresight"]]
    lines += ["", f"Their chips by gameweek (% of sample): {r['chips']}", f"Your chips: {r['your_chips']}", "",
              f"Held by the sample, not by you (GW{r['now']['next_gw']}):"]
    lines += [f"  {p['name']:16} {p['pos']} £{p['price']}m  {p['top_share']}%  next five {p['next5']}" for p in r["now"]["missing"]]
    lines += ["Yours that they mostly do not hold:"]
    lines += [f"  {p['name']:16} {p['pos']} £{p['price']}m  {p['top_share']}%  next five {p['next5']}" for p in r["now"]["yours_alone"]]
    if r.get("forecast"):
        lines += ["", f"Forecast saved before the deadline: {r['forecast']}"]
    return "\n".join(lines)


def latest() -> dict | None:
    files = sorted(folder().glob("review_gw*.json"), key=lambda p: int(p.stem.split("gw")[1]))
    return _read(files[-1]) if files else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if a.show:
        r = latest()
        print(text(r) if r else "No review yet.")
        return
    conn = db.connect()
    boot, fixtures, summaries, ready = service.load_ingested(conn)
    saved = save_forecast(boot, fixtures, summaries, ready)
    log.info("forecast saved: %s", saved)
    if not config.TEAM_ID or ready < 1 or ((folder() / f"review_gw{ready}.json").exists() and not a.force):
        log.info("no new gameweek to review (latest final: GW%s)", ready)
        return
    cache = folder() / "cache"                       # holds manager ids, so it is removed once the review is written
    panel = collect(FPLClient(cache_dir=cache), ready)
    if len(panel["m"]) < SAMPLE // 2:
        log.warning("only %s managers read; will retry next run", len(panel["m"]))
        (folder() / f"panel_gw{ready}.json").unlink(missing_ok=True)
        return
    print(text(review(conn, FPLClient(), panel, int(config.TEAM_ID), ready)))
    shutil.rmtree(cache, ignore_errors=True)


if __name__ == "__main__":
    main()

"""Two questions people ask every week. "Is he worth keeping, and will this squad hold up without a chip?" (squad) and
"this one or that one?" (compare). Both read the projections every other page reads, over the next WEEKS gameweeks.

squad() starts from the fifteen you will own after this week's planned moves. Each player is judged by what the best replacement you
could afford would add to your best eleven from next week on: a man who never leaves your bench costs nothing, however little he scores.
"""
from __future__ import annotations

import json
import logging
import time

from . import cards, model, optimiser, planner, prices, recommend, rules, strategy, valuation
from .decide import CLOSE
from .pitch import POS, team_fixtures
from .squad import gw_context, load_squad
from .squad import stamp as squad_stamp

log = logging.getLogger(__name__)
WEEKS = 6
SELL = 4.0                 # points over the later weeks: worth a transfer of its own (CLOSE to SELL: only with one to spare)
COLD = 2.5                 # points a game below his projection lately: "watch"
TRIED = 15                 # replacements looked at per player


def _recent(summaries: dict, live: dict, pid: int, cur: int, ready: int, n: int = 6) -> list[dict]:
    """His last n gameweeks: {"gw", "min", "pts"}. The latest comes from the live feed until FPL has made it final."""
    rows: dict[int, dict] = {}
    for h in (summaries.get(pid) or summaries.get(str(pid)) or {}).get("history", []):
        if h["round"] <= ready or not live:
            g = rows.setdefault(h["round"], {"gw": h["round"], "min": 0, "pts": 0})
            g["min"] += h["minutes"]
            g["pts"] += h["total_points"]
    if cur > ready and pid in live:
        rows[cur] = {"gw": cur, "min": live[pid].get("minutes", 0), "pts": live[pid].get("total_points", 0)}
    return [rows[g] for g in sorted(rows)][-n:]


def _live(client, cur: int, ready: int) -> dict:
    """{player: stats} of the gameweek that is played but not final, once all its matches are over."""
    if cur <= ready:
        return {}
    try:
        fx = [f for f in client.fixtures() if f.get("event") == cur]
        if not fx or not all(f.get("finished") or f.get("finished_provisional") for f in fx):
            return {}
        return {e["id"]: e.get("stats") or {} for e in client.live(cur)["elements"]}
    except Exception:
        log.info("latest gameweek not available", exc_info=True)
        return {}


class _View:
    """What both questions need, worked out once."""

    def __init__(self, conn_data, client):
        self.boot, self.fixtures, self.summaries, self.ready = conn_data
        self.cur, self.nxt = gw_context(self.boot["events"])
        self.gws = list(range(self.nxt, min(38, self.nxt + WEEKS - 1) + 1))
        self.players = {e["id"]: e for e in self.boot["elements"]}
        self.teams = {t["id"]: t for t in self.boot["teams"]}
        self.scores = recommend.score_players(self.boot, self.fixtures, self.summaries, self.ready, self.nxt, 38 - self.nxt + 1)
        self.fx = {g: team_fixtures(self.fixtures, self.teams, g) for g in self.gws}
        self.live = _live(client, self.cur, self.ready)
        self.played = cards.played(self.fixtures)

    def xp(self, pid: int, g: int) -> float:
        return self.scores[pid].by_gw.get(g, 0.0)

    def week(self, pid: int, g: int) -> dict:
        fs = self.fx[g].get(self.players[pid]["team"], [])
        return {"gw": g, "xp": round(self.xp(pid, g), 1), "fixtures": [{"opp": f["opp"], "home": f["home"], "fdr": f["fdr"]} for f in fs]}

    def card(self, pid: int) -> dict:
        e = self.players[pid]
        r = _recent(self.summaries, self.live, pid, self.cur, self.ready)
        return {"id": pid, "name": e["web_name"], "team": self.teams[e["team"]]["short_name"], "pos": POS[e["element_type"]], "price": e["now_cost"] / 10,
                "status": e.get("status", "a"), "chance": e.get("chance_of_playing_next_round"), "news": e.get("news") or "",
                "flag": prices.flag(e)["dir"], **cards.of(e, self.played), "recent": r,
                "avg": round(sum(x["pts"] for x in r) / len(r), 1) if r else None, "full": sum(x["min"] >= 80 for x in r), "last_min": r[-1]["min"] if r else None}

    def eleven(self, ids, g: int) -> float:
        return valuation.squad_xp(self.players, self.scores, ids, g)


def _cold(c: dict, expect: float) -> bool:
    """Scoring far less than projected over his last few games: not proof of anything, but worth watching."""
    return c["avg"] is not None and len(c["recent"]) >= 4 and expect - c["avg"] >= COLD


def _reason(v: _View, c: dict, best: dict | None, starts: int, later: int, expect: float) -> str:
    out = []
    if c["status"] != "a" and c["news"]:
        out.append(c["news"].rstrip(".") + ".")
    if best and best["gain"] >= CLOSE:
        out.append(f"{best['name']} (£{best['price']:.1f}m) would add about {best['gain']:.1f} points to your eleven over GW{v.gws[1]}–{v.gws[-1]}.")
    if c["last_min"] is not None and c["last_min"] < 46 and c["status"] == "a":
        out.append(f"Played only {c['last_min']} minutes last time.")
    out.append("In your best eleven every week after this one." if starts == later else "Not needed in your best eleven after this week." if not starts
               else f"In your best eleven for {starts} of the {later} weeks after this one.")
    if starts and _cold(c, expect):
        out.append(f"Averaging {c['avg']} points lately against {expect:.1f} projected.")
    return " ".join(out)


_CACHE: dict = {}
TTL = 600


def cached(conn_data, client, team_id: int, plan: dict | None = None) -> dict:
    """squad(), kept for a while: it takes seconds, and only your squad, your plan, a price or the projections change it."""
    boot = conn_data[0]
    sq = load_squad(client, team_id, boot)
    key = (team_id, json.dumps([(plan or {}).get("transfers") or [], (plan or {}).get("chips") or []], sort_keys=True), recommend.projections_at(), conn_data[3], squad_stamp(),
           sq.bank, sq.free_transfers, tuple((p.element, p.sell_price) for p in sq.picks), sum(e["now_cost"] for e in boot["elements"]),
           sum(e.get("status") != "a" for e in boot["elements"]))
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    out = squad(conn_data, client, team_id, plan)
    if len(_CACHE) > 8:
        _CACHE.clear()
    _CACHE[key] = (time.time(), out)
    return out


def squad(conn_data, client, team_id: int, plan: dict | None = None) -> dict:
    """Your fifteen after this week's planned moves: keep or sell, week by week, and the free transfers worth making without any chip."""
    v = _View(conn_data, client)
    if len(v.gws) < 2:
        raise ValueError("The season is over after this gameweek")
    sq = load_squad(client, team_id, v.boot)
    transfers = planner.coming((plan or {}).get("transfers"), v.nxt)
    chips = [c for c in planner.coming((plan or {}).get("chips"), v.nxt) if int(c["gw"]) == v.nxt]          # later chips are left out on purpose
    now = [t for t in transfers if int(t["gw"]) == v.nxt]
    states, ledger = planner.simulate(sq, v.players, now, v.nxt, chips)
    start = states[v.nxt]["carry"]
    picks, bank, ft = dict(start["picks"]), start["bank"], ledger[1]["ft_before"]
    later = v.gws[1:]
    base = {g: v.eleven(picks, g) for g in v.gws}
    sheet = {g: valuation.lineup(v.players, v.scores, picks, g) for g in v.gws}
    xi = {g: {p["id"] for p in sheet[g]["xi"]} for g in v.gws}

    clubs: dict[int, int] = {}
    for i in picks:
        clubs[v.players[i]["team"]] = clubs.get(v.players[i]["team"], 0) + 1
    total = {i: sum(v.xp(i, g) for g in later) for i in v.players if i in v.scores}
    rows = []
    for o, sell in picks.items():
        e = v.players[o]
        cands = sorted((i for i, p in v.players.items() if i not in picks and i in v.scores and p["element_type"] == e["element_type"] and p["now_cost"] <= bank + sell
                        and p.get("status") == "a" and v.scores[i].p_play >= 0.75
                        and clubs.get(p["team"], 0) - (p["team"] == e["team"]) < rules.MAX_PER_TEAM), key=lambda i: -total[i])[:TRIED]
        gain = {i: sum(v.eleven((set(picks) - {o}) | {i}, g) - base[g] for g in later) for i in cands}
        top = max(gain, key=gain.get, default=None)
        best = {"id": top, "name": v.players[top]["web_name"], "team": v.teams[v.players[top]["team"]]["short_name"], "price": v.players[top]["now_cost"] / 10,
                "gain": round(gain[top], 1)} if top is not None and gain[top] >= CLOSE else None
        c, starts = v.card(o), sum(o in xi[g] for g in later)
        verdict = "sell" if best and best["gain"] >= SELL else "upgrade" if best else "keep" if starts * 2 >= len(later) else "bench"
        if verdict == "keep" and ((c["last_min"] is not None and c["last_min"] < 46) or c["status"] != "a" or _cold(c, total[o] / len(later))):
            verdict = "watch"
        rows.append({**c, "sell": sell / 10, "new": any(int(t["in"]) == o for t in now), "verdict": verdict, "best": best, "starts": starts,
                     "reason": _reason(v, c, best, starts, len(later), total[o] / len(later)),
                     "weeks": [{**v.week(o, g), "start": o in xi[g]} for g in v.gws]})
    order = {"sell": 0, "upgrade": 1, "watch": 2, "keep": 3, "bench": 4}
    rows.sort(key=lambda r: (order[r["verdict"]], -(r["best"]["gain"] if r["best"] else 0), -sum(w["xp"] for w in r["weeks"])))

    fixed: dict = {}
    for t in transfers:
        if int(t["gw"]) > v.nxt:
            fixed.setdefault(int(t["gw"]), []).append((int(t["out"]), int(t["in"])))
    squads, moves, _left = optimiser.free_transfers_path(v.players, v.scores, picks, bank, later, ft, strategy.FT_VALUE, fixed=fixed or None)
    path = []
    held, money = ft, bank
    for g in v.gws:
        mv = [m for m in moves if m["gw"] == g]
        ids = set(squads.get(g, picks)) if g != v.nxt else set(picks)
        said = []
        for m in mv:
            stays = [k for k in later if k >= g and m["in"] in squads[k] and m["out"] not in squads[k]]
            worth = sum(v.eleven(squads[k], k) - v.eleven((set(squads[k]) - {m["in"]}) | {m["out"]}, k) for k in stays)
            said.append({"out": m["out"], "in": m["in"], "out_name": v.players[m["out"]]["web_name"], "in_name": v.players[m["in"]]["web_name"],
                         "price": v.players[m["in"]]["now_cost"] / 10, "gain": round(worth, 1), "planned": bool(m.get("planned"))})
        path.append({"gw": g, "hold": round(base[g] if g != v.nxt else valuation.squad_xp(v.players, v.scores, picks, g, chips[0]["chip"] if chips and chips[0]["chip"] in ("bboost", "3xc") else None), 1),
                     "with_moves": round(v.eleven(ids, g), 1), "moves": said, "free": None if g == v.nxt else held})
        if g != v.nxt:
            held = min(max(held - len(mv), 0) + 1, rules.MAX_BANKED_FREE_TRANSFERS)
    return {"gw": v.nxt, "gws": v.gws, "missing": v.cur if v.cur > v.ready else None, "bank": bank / 10, "chip": chips[0]["chip"] if chips else None, "planned": len(now), "players": rows, "path": path,
            "hold_total": round(sum(base[g] for g in later), 1), "moves_total": round(sum(p["with_moves"] for p in path[1:]), 1)}


# ---------- this one or that one ----------
def _facts(v: _View, pid: int) -> dict:
    e = v.players[pid]
    f = lambda k: float(e.get(k) or 0)
    n90 = (e.get("minutes") or 0) / 90
    return {**v.card(pid), "weeks": [v.week(pid, g) for g in v.gws], "total": round(sum(v.xp(pid, g) for g in v.gws), 1), "owned": f("selected_by_percent"),
            "points": e.get("total_points", 0), "minutes": e.get("minutes", 0), "goals": e.get("goals_scored", 0), "assists": e.get("assists", 0),
            "clean_sheets": e.get("clean_sheets", 0), "xgi90": round((f("expected_goals") + f("expected_assists")) / n90, 2) if n90 >= 3 else None}


def compare(conn_data, client, a: int, b: int) -> dict:
    """Two players over the next WEEKS gameweeks, and a plain answer: the better one, or too close to call."""
    v = _View(conn_data, client)
    if a == b or a not in v.players or b not in v.players or a not in v.scores or b not in v.scores:
        raise ValueError("Choose two different players")
    A, B = _facts(v, a), _facts(v, b)
    for x, pid in ((A, a), (B, b)):
        try:                      # why he scores what he does next week, from the same breakdown as his own page
            ex = model.explain(v.boot, v.fixtures, v.summaries, v.nxt, pid, v.nxt)["fixtures"]
            x["clean_sheet"] = round(100 * ex[0]["inputs"]["p_clean_sheet"]) if ex else None
        except Exception:
            x["clean_sheet"] = None
    gap = lambda gws: round(sum(v.xp(a, g) - v.xp(b, g) for g in gws), 1)
    first, rest, whole = gap(v.gws[:1]), gap(v.gws[1:]), gap(v.gws)
    lead = lambda d: (A if d > 0 else B)["name"]
    ahead, behind = (A, B) if whole >= 0 else (B, A)
    span = f"GW{v.gws[0]}–{v.gws[-1]}"
    lines = []
    if abs(whole) < CLOSE:
        title, sure = "Too close to call", {"level": "low", "label": "Either is fine"}
        lines.append(f"Only {abs(whole):.1f} points between them over {span}." if whole else f"Level over {span}.")
    else:
        title = f"{ahead['name']} is the better pick"
        sure = {"level": "high", "label": "Clear call"} if abs(whole) >= SELL else {"level": "mid", "label": "Slight edge"}
        lines.append(f"{abs(whole):.1f} points more than {behind['name']} over {span}.")
    if len(v.gws) > 1 and first * rest < 0 and max(abs(first), abs(rest)) >= 0.5:
        lines.append(f"{lead(first)} is ahead this week (by {abs(first):.1f}), {lead(rest)} after it (by {abs(rest):.1f}).")
    for x, y in ((A, B), (B, A)):
        if x["status"] != "a" and x["news"]:
            lines.append(f"{x['name']}: {x['news'].rstrip('.')}.")
        elif x["recent"] and x["full"] <= len(x["recent"]) // 2 and y["full"] > x["full"]:
            lines.append(f"{x['name']} played 80 minutes or more in {"only " + str(x['full']) if x['full'] else "none"} of the last {len(x['recent'])} games; {y['name']} did in {y['full']} of {len(y['recent'])}.")
        if x["yc_to_ban"] == 1:
            lines.append(f"{x['name']} is one yellow card from a ban.")
    if A["xgi90"] is not None and B["xgi90"] is not None and abs(A["xgi90"] - B["xgi90"]) >= 0.1:
        hi, lo = (A, B) if A["xgi90"] > B["xgi90"] else (B, A)
        lines.append(f"{hi['name']} has had more goal threat: {hi['xgi90']} expected goals and assists per 90 minutes, against {lo['xgi90']}.")
    if A["price"] != B["price"]:
        lo, hi = sorted((A, B), key=lambda x: x["price"])
        lines.append(f"{lo['name']} is £{hi['price'] - lo['price']:.1f}m cheaper.")
    if A["pos"] != B["pos"]:
        lines.append("They play in different positions, so one cannot directly replace the other.")
    return {"gws": v.gws, "missing": v.cur if v.cur > v.ready else None, "a": A, "b": B, "title": title, "sure": sure, "lines": lines, "gap": whole, "pick": None if abs(whole) < CLOSE else ahead["id"]}

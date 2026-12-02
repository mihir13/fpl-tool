"""Per-gameweek pitch view data: played GWs (real picks + points) and future GWs (projected XI).

played   gw <= current: the manager's real picks from the API, points from ingested summaries,
         automatic substitutions applied so the XI shown is the one that scored.
projected gw > current: the current squad (plus transfers already made), best legal XI by
         projected points, with each player's fixtures (blank/double aware) for that GW.
"""
from __future__ import annotations

from . import config, recommend
from .squad import gw_context, load_squad

POS = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}
FINISHED_TTL = 30 * 86400


def team_fixtures(fixtures: list[dict], teams: dict[int, dict], gw: int) -> dict[int, list[dict]]:
    """{team_id: [fixture dicts]} for one gameweek (empty list/missing key = blank)."""
    out: dict[int, list[dict]] = {}
    for f in fixtures:
        if f.get("event") != gw:
            continue
        for side, own, opp, fdr in (("h", f["team_h"], f["team_a"], f.get("team_h_difficulty")),
                                    ("a", f["team_a"], f["team_h"], f.get("team_a_difficulty"))):
            hs, as_ = f.get("team_h_score"), f.get("team_a_score")
            score = None if hs is None or as_ is None else (f"{hs}-{as_}")
            out.setdefault(own, []).append({
                "opp": teams[opp]["short_name"], "home": side == "h", "fdr": fdr,
                "kickoff": f.get("kickoff_time"), "finished": bool(f.get("finished")), "score": score})
    for fl in out.values():
        fl.sort(key=lambda x: x["kickoff"] or "")
    return out


def best_xi(players: list[dict]) -> tuple[list[dict], list[dict]]:
    """players: dicts with 'pos' (1-4) and 'xp'. Returns (xi sorted GK..FWD, bench in order).
    Legal formations: 1 GK, 3-5 DEF, 2-5 MID, 1-3 FWD."""
    by_pos = {k: sorted([p for p in players if p["pos"] == k], key=lambda p: -p["xp"]) for k in POS}
    gk = by_pos[1][:1]
    xi = gk + by_pos[2][:3] + by_pos[3][:2] + by_pos[4][:1]
    cap = {2: 5, 3: 5, 4: 3}
    used = {id(p) for p in xi}
    rest = sorted([p for k in (2, 3, 4) for p in by_pos[k] if id(p) not in used], key=lambda p: -p["xp"])
    counts = {k: sum(1 for p in xi if p["pos"] == k) for k in cap}
    for p in rest:
        if len(xi) == 11:
            break
        if counts[p["pos"]] < cap[p["pos"]]:
            xi.append(p); counts[p["pos"]] += 1
    xi.sort(key=lambda p: (p["pos"], -p["xp"]))
    chosen = {id(p) for p in xi}
    bench_gk = [p for p in by_pos[1] if id(p) not in chosen]
    bench_out = sorted([p for p in players if id(p) not in chosen and p["pos"] != 1], key=lambda p: -p["xp"])
    return xi, bench_gk + bench_out


def gw_list(boot: dict, history_rows: dict[int, dict]) -> list[dict]:
    out = []
    for e in boot["events"]:
        row = history_rows.get(e["id"])
        out.append({"gw": e["id"], "deadline": e["deadline_time"], "finished": e["finished"],
                    "current": e.get("is_current", False), "next": e.get("is_next", False),
                    "points": row["points"] if row else None, "average": e.get("average_entry_score")})
    return out


def _stats_for(summary: dict | None, gw: int) -> dict:
    rows = [r for r in (summary or {}).get("history", []) if r.get("round") == gw]
    if not rows:
        return {"pts": None, "minutes": None, "stats": {}}
    keys = ("goals_scored", "assists", "clean_sheets", "bonus", "yellow_cards", "red_cards",
            "saves", "own_goals", "penalties_missed", "defensive_contribution")
    stats = {k: sum(r.get(k) or 0 for r in rows) for k in keys}
    return {"pts": sum(r["total_points"] for r in rows), "minutes": sum(r["minutes"] for r in rows),
            "stats": {k: v for k, v in stats.items() if v}}


def build(conn_data, client, team_id: int, gw: int | None = None) -> dict:
    """conn_data = (boot, fixtures, summaries, ready_gw) from service.load_ingested."""
    boot, fixtures, summaries, ready_gw = conn_data
    cur, nxt = gw_context(boot["events"])
    gw = gw or nxt
    if not 1 <= gw <= 38:
        raise ValueError("gw must be 1-38")
    players = {e["id"]: e for e in boot["elements"]}
    teams = {t["id"]: t for t in boot["teams"]}
    events = {e["id"]: e for e in boot["events"]}
    hist = client.history(team_id)
    hrows = {r["event"]: r for r in hist["current"]}
    chips_by_gw = {c["event"]: c["name"] for c in hist.get("chips", [])}
    tf = team_fixtures(fixtures, teams, gw)

    def summary(pid):
        return summaries.get(str(pid)) or summaries.get(pid)

    def card(pid, **extra):
        p = players[pid]
        news = p.get("news") or ""
        return {"id": pid, "name": p["web_name"], "team": teams[p["team"]]["short_name"],
                "team_code": p.get("team_code", p["team"]), "pos": POS[p["element_type"]], "price": p["now_cost"] / 10,
                "fixtures": tf.get(p["team"], []), "status": p.get("status", "a"),
                "chance": p.get("chance_of_playing_next_round"), "news": news,
                "form": float(p.get("form") or 0), "selected": p.get("selected_by_percent"), **extra}

    squad = load_squad(client, team_id, boot)
    base = {"bank_now": squad.bank / 10, "free_transfers_now": squad.free_transfers, "gw": gw, "current_gw": cur, "next_gw": nxt, "gws": gw_list(boot, hrows),
            "deadline": events[gw]["deadline_time"], "average": events[gw].get("average_entry_score"),
            "highest": events[gw].get("highest_score"), "ready_gw": ready_gw}

    if gw <= cur:
        picks_resp = client.picks(team_id, gw, ttl=FINISHED_TTL if events[gw]["finished"] else None)
        eh = picks_resp["entry_history"]
        picks = picks_resp["picks"]
        xi_ids = {p["element"] for p in picks if p["position"] <= 11}
        subs = {s["element_in"]: "in" for s in picks_resp.get("automatic_subs", [])}
        subs.update({s["element_out"]: "out" for s in picks_resp.get("automatic_subs", [])})
        for s in picks_resp.get("automatic_subs", []):
            xi_ids.discard(s["element_out"]); xi_ids.add(s["element_in"])
        cards = []
        for pk in picks:
            st = _stats_for(summary(pk["element"]), gw)
            mult = pk["multiplier"]
            starter = pk["element"] in xi_ids
            cards.append(card(pk["element"], slot=pk["position"], captain=pk["is_captain"], vice=pk["is_vice_captain"],
                              multiplier=mult if starter else 0, sub=subs.get(pk["element"]),
                              pts=st["pts"], minutes=st["minutes"], stats=st["stats"],
                              total=None if st["pts"] is None else st["pts"] * (mult if starter else 0),
                              starter=starter))
        xi = sorted([c for c in cards if c["starter"]], key=lambda c: (list(POS.values()).index(c["pos"]), c["slot"]))
        bench = sorted([c for c in cards if not c["starter"]], key=lambda c: c["slot"])
        base.update(mode="played" if events[gw]["finished"] else "live",
                    provisional=not events[gw].get("data_checked", False),
                    xi=xi, bench=bench, chip=picks_resp.get("active_chip") or chips_by_gw.get(gw),
                    summary={"points": eh["points"], "net_points": eh["points"] - eh["event_transfers_cost"],
                             "hit": eh["event_transfers_cost"], "transfers": eh["event_transfers"],
                             "bench_points": eh["points_on_bench"], "rank": eh["rank"],
                             "overall_rank": eh["overall_rank"], "total_points": eh["total_points"],
                             "bank": eh["bank"] / 10, "value": eh["value"] / 10})
        return base

    # projected: current squad (incl. transfers already made for next GW), best XI
    scores = recommend.score_players(boot, fixtures, summaries, ready_gw, nxt, 38 - nxt + 1)
    pool = []
    for pk in squad.picks:
        s = scores[pk.element]
        pool.append({"pos": players[pk.element]["element_type"], "xp": s.by_gw.get(gw, 0.0), "pk": pk, "score": s})
    xi_raw, bench_raw = best_xi(pool)
    cap_id = max(xi_raw, key=lambda p: p["xp"])["pk"].element if xi_raw else None
    vice_id = next((p["pk"].element for p in sorted(xi_raw, key=lambda p: -p["xp"]) if p["pk"].element != cap_id), None)

    def pcard(p, starter, slot):
        pid = p["pk"].element
        mult = 2 if pid == cap_id else 1
        return card(pid, slot=slot, captain=pid == cap_id, vice=pid == vice_id, starter=starter,
                    multiplier=mult if starter else 0, xp=round(p["xp"], 2), p_play=p["score"].p_play,
                    total=round(p["xp"] * mult, 2) if starter else 0, sell=p["pk"].sell_price / 10)

    xi = [pcard(p, True, i + 1) for i, p in enumerate(xi_raw)]
    bench = [pcard(p, False, 12 + i) for i, p in enumerate(bench_raw)]
    proj_total = round(sum(c["total"] for c in xi), 1)
    base.update(mode="projected", xi=xi, bench=bench, chip=None,
                summary={"xpoints": proj_total, "bank": squad.bank / 10, "free_transfers": squad.free_transfers,
                         "pending_transfers": squad.pending_transfers,
                         "blanks": sum(1 for c in xi + bench if not c["fixtures"]),
                         "doubles": sum(1 for c in xi + bench if len(c["fixtures"]) > 1)})
    return base

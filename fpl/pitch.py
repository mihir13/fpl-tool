"""Per-gameweek pitch view data: played GWs (real picks + points) and future GWs (projected XI).

played   gw <= current: the manager's real picks from the API, points from ingested summaries,
         automatic substitutions applied so the XI shown is the one that scored.
projected gw > current: the current squad (plus transfers already made), best legal XI by
         projected points, with each player's fixtures (blank/double aware) for that GW.
"""
from __future__ import annotations

import logging

from . import cards as ycards, chips as chipmod, planner, prices, recommend, rules
from .squad import gw_context, load_squad

POS = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}
FINISHED_TTL = 30 * 86400


def _pflag(p: dict) -> dict:
    f = prices.flag(p)
    return {"dir": f["dir"], "eta": f["eta"], "pct": f["pct"]}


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


def autosub_order(bench: list[dict]) -> list[dict]:
    """Default bench priority: the reserve keeper (listed first, as on FPL), then outfield players by points if they play.
    A substitute who does not play is simply passed over, so his chance of playing should not push him down the order
    (formation limits aside). bench: rows with 'pos', 'xp' and 'score' (PlayerScore)."""
    def if_plays(p):
        q = p["score"].p_play
        return p["xp"] / q if q > 0 else 0.0
    gk = [p for p in bench if p["pos"] == 1]
    return gk + sorted((p for p in bench if p["pos"] != 1), key=lambda p: (-if_plays(p), -p["xp"]))


def lineup_xp(pool: list[dict], chip: str | None = None) -> float:
    """Expected points of the best XI + captain; triple captain adds a third multiple, bench boost adds the bench."""
    xi, bench = best_xi(pool)
    cap = max((p["xp"] for p in xi), default=0.0)
    total = sum(p["xp"] for p in xi) + cap
    if chip == "3xc":
        total += cap
    elif chip == "bboost":
        total += sum(p["xp"] for p in bench)
    return total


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
            "saves", "own_goals", "penalties_missed", "penalties_saved", "goals_conceded", "defensive_contribution")
    stats = {k: sum(r.get(k) or 0 for r in rows) for k in keys}
    return {"pts": sum(r["total_points"] for r in rows), "minutes": sum(r["minutes"] for r in rows),
            "stats": {k: v for k, v in stats.items() if v}}


def build(conn_data, client, team_id: int, gw: int | None = None, transfers: list[dict] | None = None,
          chips: list[dict] | None = None) -> dict:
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
    played = ycards.played(fixtures)

    def summary(pid):
        return summaries.get(str(pid)) or summaries.get(pid)

    def card(pid, **extra):
        p = players[pid]
        news = p.get("news") or ""
        return {"id": pid, "name": p["web_name"], "team": teams[p["team"]]["short_name"],
                "team_code": p.get("team_code", p["team"]), "pos": POS[p["element_type"]], "price": p["now_cost"] / 10,
                "fixtures": tf.get(p["team"], []), "status": p.get("status", "a"),
                "chance": p.get("chance_of_playing_next_round"), "news": news,
                "form": float(p.get("form") or 0), "selected": p.get("selected_by_percent"),
                "price_flag": _pflag(p), **ycards.of(p, played), **extra}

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
        live_info = None
        if not events[gw]["finished"]:        # current GW: use real-time points (same source as Home), not FPL's lagging picks totals
            try:
                from . import live as livemod      # live imports this module, so import lazily
                L = livemod.build(conn_data, client, team_id, gw)
            except Exception:
                L = None
            if L:
                by = {r["id"]: r for r in L["xi"] + L["bench"]}
                bb = (picks_resp.get("active_chip") or chips_by_gw.get(gw)) == "bboost"
                for c in cards:
                    r = by.get(c["id"])
                    if not r:
                        continue
                    c.update(pts=r["pts"], total=r["total"], minutes=r["minutes"], stats=r["stats"], sub=r["sub"],
                             state=r["state"], multiplier=max(r["mult"], 1) if r["counts"] else 0)
                    if not bb:
                        c["starter"] = bool(r["counts"])
                live_info = {"points": L["gross"], "net": L["total"], "to_play": L["to_play"], "in_play": L.get("in_play", 0),
                             "yet_to_play": L.get("yet_to_play", 0), "bonus_pending": L["bonus_pending"],
                             "bench_points": sum(r["pts"] for r in L["xi"] + L["bench"] if not r["counts"] and r["pts"])}
        xi = sorted([c for c in cards if c["starter"]], key=lambda c: (list(POS.values()).index(c["pos"]), c["slot"]))
        bench = sorted([c for c in cards if not c["starter"]], key=lambda c: c["slot"])
        base.update(mode="played" if events[gw]["finished"] else "live",
                    provisional=not events[gw].get("data_checked", False),
                    xi=xi, bench=bench, chip=picks_resp.get("active_chip") or chips_by_gw.get(gw),
                    live=live_info,
                    summary={"points": live_info["points"] if live_info else eh["points"],
                             "net_points": live_info["net"] if live_info else eh["points"] - eh["event_transfers_cost"],
                             "hit": eh["event_transfers_cost"], "transfers": eh["event_transfers"],
                             "bench_points": live_info["bench_points"] if live_info else eh["points_on_bench"], "rank": eh["rank"],
                             "overall_rank": eh["overall_rank"], "total_points": eh["total_points"],
                             "prev_overall_rank": (hrows.get(gw - 1) or {}).get("overall_rank"),
                             "prev_rank": (hrows.get(gw - 1) or {}).get("rank"),
                             "bank": eh["bank"] / 10, "value": eh["value"] / 10})
        return base

    # projected: current squad (incl. transfers already made for next GW) + planned transfers and chips
    scores = recommend.score_players(boot, fixtures, summaries, ready_gw, nxt, 38 - nxt + 1)
    try:    # the same top-10k nudge strategy.build applies, so the XI and captain shown are the ones the optimiser chose
        from . import tiers      # imported here: tiers is only needed for projected weeks
        if scores:
            scores, _ = tiers.crowd_adjust(boot, scores, sorted(next(iter(scores.values())).by_gw))
    except Exception:
        logging.getLogger(__name__).exception("crowd signal unavailable")
    states, ledger = planner.simulate(squad, players, transfers or [], nxt, chips)
    chip_at = {r["gw"]: r["chip"] for r in ledger if r["chip"]}
    base_ids = [p.element for p in squad.picks]

    def pool_for(picks: dict[int, int], g: int):
        return [{"pos": players[e]["element_type"], "xp": scores[e].by_gw.get(g, 0.0), "id": e,
                 "sell": sp, "score": scores[e]} for e, sp in picks.items()]

    last_plan = max([r["gw"] for r in ledger if r["moves"] or r["chip"]], default=nxt)
    end = min(38, max(nxt + 4, last_plan + 4))
    base_picks = {p.element: p.sell_price for p in squad.picks}
    base_xp = sum(lineup_xp(pool_for(base_picks, g)) for g in range(nxt, end + 1))
    plan_xp = sum(lineup_xp(pool_for(states[g]["picks"], g), chip_at.get(g)) for g in range(nxt, end + 1))
    hits = sum(r["hit"] for r in ledger if r["gw"] <= end)

    state = states[gw]
    chip = chip_at.get(gw)
    pool = pool_for(state["picks"], gw)
    xi_raw, bench_raw = best_xi(pool)
    bench_raw = autosub_order(bench_raw)
    cap_id = max(xi_raw, key=lambda p: p["xp"])["id"] if xi_raw else None
    vice_id = next((p["id"] for p in sorted(xi_raw, key=lambda p: -p["xp"]) if p["id"] != cap_id), None)

    def pcard(p, starter, slot):
        pid = p["id"]
        mult = (3 if chip == "3xc" else 2) if pid == cap_id else 1
        if not starter and chip == "bboost":
            mult = 1
        played = starter or chip == "bboost"
        return card(pid, slot=slot, captain=pid == cap_id, vice=pid == vice_id, starter=starter,
                    multiplier=mult if played else 0, xp=round(p["xp"], 2), p_play=p["score"].p_play,
                    total=round(p["xp"] * mult, 2) if played else 0, sell=p["sell"] / 10,
                    new=pid not in base_ids)

    xi = [pcard(p, True, i + 1) for i, p in enumerate(xi_raw)]
    bench = [pcard(p, False, 12 + i) for i, p in enumerate(bench_raw)]
    planned = [dict(m, out_name=players[m["out"]]["web_name"], in_name=players[m["in"]]["web_name"])
               for r in ledger for m in r["moves"]]
    used_for_avail = list(squad.chips_used) + [{"name": c, "event": g} for g, c in chip_at.items() if g != gw]
    base.update(mode="projected", xi=xi, bench=bench, chip=chip,
                summary={"xpoints": round(sum(c["total"] for c in xi + bench), 1), "bank": state["bank"] / 10,
                         "free_transfers": ledger[gw - nxt]["ft_before"],
                         "pending_transfers": squad.pending_transfers,
                         "blanks": sum(1 for c in xi + bench if not c["fixtures"]),
                         "doubles": sum(1 for c in xi + bench if len(c["fixtures"]) > 1)},
                plan={"transfers": planned, "horizon": [nxt, end], "hits": hits,
                      "chips": [{"gw": g, "chip": c, "label": chipmod.LABELS[c]} for g, c in sorted(chip_at.items())],
                      "chips_avail": chipmod.available_chips(used_for_avail, gw),
                      "base_xp": round(base_xp, 1), "plan_xp": round(plan_xp, 1),
                      "net": round(plan_xp - base_xp - hits, 1),
                      "ledger": [{"gw": r["gw"], "ft_before": r["ft_before"], "transfers": r["transfers"],
                                  "hit": r["hit"], "bank": r["bank"], "chip": r["chip"]}
                                 for r in ledger if r["gw"] <= max(end, last_plan)]})
    return base


def candidates(conn_data, client, team_id: int, gw: int, transfers: list[dict], out_id: int,
               q: str = "", limit: int = 40, chips: list[dict] | None = None) -> dict:
    """Replacement options for `out_id` in `gw` given the plan so far, best projected points first."""
    boot, fixtures, summaries, ready_gw = conn_data
    cur, nxt = gw_context(boot["events"])
    if not nxt <= gw <= 38:
        raise ValueError(f"gw must be {nxt}-38")
    players = {e["id"]: e for e in boot["elements"]}
    teams = {t["id"]: t for t in boot["teams"]}
    squad = load_squad(client, team_id, boot)
    scores = recommend.score_players(boot, fixtures, summaries, ready_gw, nxt, 38 - nxt + 1)
    prior = [t for t in transfers if int(t["gw"]) <= gw]
    states, _ = planner.simulate(squad, players, prior, nxt, [c for c in (chips or []) if int(c["gw"]) <= gw])
    st = states[gw]
    free_chip = any(int(c["gw"]) == gw and c["chip"] in ("wildcard", "freehit") for c in (chips or []))
    if out_id not in st["picks"]:
        raise ValueError("Player is not in the squad at that point")
    po = players[out_id]
    budget = st["bank"] + st["picks"][out_id]
    team_counts: dict[int, int] = {}
    for e in st["picks"]:
        if e != out_id:
            team_counts[players[e]["team"]] = team_counts.get(players[e]["team"], 0) + 1
    end = min(38, gw + 4)
    fx = {g: team_fixtures(fixtures, teams, g) for g in range(gw, min(38, gw + 2) + 1)}
    ql = q.strip().lower()
    out = []
    for e, p in players.items():
        if e in st["picks"] or p["element_type"] != po["element_type"] or p["now_cost"] > budget:
            continue
        if team_counts.get(p["team"], 0) >= rules.MAX_PER_TEAM or p.get("status") == "u":
            continue
        if ql and ql not in p["web_name"].lower() and ql not in teams[p["team"]]["short_name"].lower():
            continue
        sc = scores[e]
        xp5 = sum(sc.by_gw.get(g, 0) for g in range(gw, end + 1))
        out.append({"id": e, "name": p["web_name"], "team": teams[p["team"]]["short_name"],
                    "team_code": p.get("team_code", p["team"]), "price": p["now_cost"] / 10,
                    "xp_gw": round(sc.by_gw.get(gw, 0), 2), "xp_5": round(xp5, 1), "form": float(p.get("form") or 0),
                    "selected": p.get("selected_by_percent"), "chance": p.get("chance_of_playing_next_round"),
                    "news": p.get("news") or "", "price_flag": _pflag(p), **ycards.of(p, ycards.played(fixtures)),
                    "fixtures": [[f["opp"], f["home"], f["fdr"]] for g in fx for f in fx[g].get(p["team"], [])]})
    out.sort(key=lambda r: -r["xp_5"])
    cur_out = scores[out_id]
    return {"out": {"id": out_id, "name": po["web_name"], "sell": st["picks"][out_id] / 10,
                    "xp_5": round(sum(cur_out.by_gw.get(g, 0) for g in range(gw, end + 1)), 1)},
            "budget": budget / 10, "window": [gw, end], "free_chip": free_chip, "candidates": out[:limit]}

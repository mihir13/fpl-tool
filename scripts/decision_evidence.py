"""Decision backtest: did following the tool beat simple alternatives? (docs/MODEL.md, "Decision backtest").

    python scripts/decision_evidence.py [team_id]     (needs ingest data plus one team's cached picks, history and transfers)
    Takes about 20 minutes; --captains, --per_decision, --season_replay or --chips runs just that section.

Replay: a decision for gameweek g sees only rounds before g, that week's prices, and no news flags (no history of them is kept,
and today's would be hindsight). Outcomes are the actual points of g and later. Transfers come from the app's own strategy
search (strategy._build), minus the parts that have no history: top-10k crowd nudge, rank re-ordering, chips.
"""
from __future__ import annotations

import glob
import json
import logging
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fpl import config, db, model, rules, service, squad as squadmod, strategy, tiers, valuation  # noqa: E402
from fpl import rank as rankmod  # noqa: E402

FIRST = 5
STARTS = (5, 7, 9, 11)          # first deadline of each season-long replay (more than one, as a single path is fragile)
TOP_POOL = 25
MIN_FORMATION = {2: 3, 3: 2, 4: 1}


# ---- pure helpers (tested in tests/test_decisions.py) ------------------------------------------------------------------
def autosub_points(xi: list[int], bench: list[int], captain: int, vice: int, pos: dict, points: dict, minutes: dict) -> int:
    """Actual points of a picked team under FPL's substitution rules. bench: in priority order."""
    team = list(xi)
    spare = [b for b in bench if minutes.get(b, 0) > 0]
    for p in xi:
        if minutes.get(p, 0) > 0:
            continue
        for b in spare:
            if (pos[b] == 1) != (pos[p] == 1):
                continue
            after = [pos[x] for x in team if x != p] + [pos[b]]
            if all(after.count(k) >= n for k, n in MIN_FORMATION.items()):
                team[team.index(p)] = b
                spare.remove(b)
                break
    total = sum(points.get(p, 0) for p in team)
    armband = captain if minutes.get(captain, 0) > 0 else vice if minutes.get(vice, 0) > 0 else None
    return total + (points.get(armband, 0) if armband is not None else 0)


def form_transfer(squad_ids, sell: dict, bank: int, players: dict, price: dict, form: dict, active: set) -> tuple | None:
    """The naive move: the affordable same-position swap with the biggest rise in average points over the last 5 weeks."""
    clubs: dict[int, int] = {}
    for e in squad_ids:
        clubs[players[e]["team"]] = clubs.get(players[e]["team"], 0) + 1
    best = None
    for o in sorted(squad_ids):
        for i in sorted(active):
            p = players[i]
            if i in squad_ids or p["element_type"] != players[o]["element_type"] or price[i] > bank + sell[o]:
                continue
            if clubs.get(p["team"], 0) - (p["team"] == players[o]["team"]) >= rules.MAX_PER_TEAM:
                continue
            rise = form.get(i, 0) - form.get(o, 0)
            if rise > 0 and (best is None or rise > best[0]):
                best = (rise, o, i)
    return (best[1], best[2]) if best else None


def summarise(diffs: list[float], reps: int = 5000) -> dict:
    """Mean of paired differences with an 80% bootstrap range."""
    d = np.array(diffs, float)
    boots = np.random.default_rng(0).choice(d, (reps, len(d))).mean(axis=1)
    return {"n": len(d), "mean": float(d.mean()), "lo": float(np.quantile(boots, 0.1)), "hi": float(np.quantile(boots, 0.9)),
            "wins": int((d > 0).sum()), "losses": int((d < 0).sum())}


# ---- the replay --------------------------------------------------------------------------------------------------------
class Season:
    def __init__(self, boot, fixtures, summaries, ready: int, team_id: int, cache_dir: Path):
        self.boot, self.fx, self.summ, self.ready = boot, fixtures, summaries, ready
        self.team_id = team_id
        self.players = {e["id"]: e for e in boot["elements"]}
        self.rows = {int(k): v.get("history", []) for k, v in summaries.items()}
        self.points, self.minutes = {}, {}
        for e, rs in self.rows.items():
            for r in rs:
                w = r["round"]
                self.points.setdefault(w, {})[e] = self.points.get(w, {}).get(e, 0) + r["total_points"]
                self.minutes.setdefault(w, {})[e] = self.minutes.get(w, {}).get(e, 0) + r["minutes"]

        def cached(pattern):
            f = glob.glob(str(cache_dir / pattern))
            if not f:
                raise SystemExit(f"missing cached file {pattern} in {cache_dir}")
            return json.loads(Path(f[0]).read_text())["data"]

        self.history = cached(f"entry__{team_id}__history*.json")
        self.moves_made = cached(f"entry__{team_id}__transfers*.json")
        self.picks = {g: [p["element"] for p in cached(f"entry__{team_id}__event__{g}__picks*.json")["picks"]]
                      for g in range(1, ready + 1)}
        self._boot, self._proj, self._tool = {}, {}, {}

    # -- what was knowable at the deadline of g ------------------------------
    def price(self, e: int, g: int) -> int:
        before = [r for r in self.rows.get(e, []) if r["round"] <= g and r.get("value")]
        if before:
            return max(before, key=lambda r: r["round"])["value"]
        return self.players[e]["now_cost"] - self.players[e].get("cost_change_start", 0)

    def boot_at(self, g: int) -> dict:
        """The bootstrap as the tool may see it before g: that week's prices, no news, not-yet-registered players hidden."""
        if g not in self._boot:
            els = [dict(e, now_cost=self.price(e["id"], g), cost_change_start=0, news="", chance_of_playing_next_round=None,
                        chance_of_playing_this_round=None,
                        status="a" if any(r["round"] <= g for r in self.rows.get(e["id"], [])) else "u")
                   for e in self.boot["elements"]]
            events = [dict(ev, is_current=ev["id"] == g - 1, is_next=ev["id"] == g, finished=ev["id"] < g,
                           data_checked=ev["id"] < g) for ev in self.boot["events"]]
            self._boot[g] = dict(self.boot, elements=els, events=events)
        return self._boot[g]

    def proj(self, g: int, upto: int | None = None) -> dict:
        upto = upto or g
        if (g, upto) not in self._proj:
            self._proj[g, upto] = model.predict(self.boot_at(g), self.fx, self.summ, list(range(g, upto + 1)), g, use_news=False)
        return self._proj[g, upto]

    def form(self, g: int, n: int = 5) -> dict:
        out = {}
        for e, rs in self.rows.items():
            past = [self.points[w][e] for w in sorted({r["round"] for r in rs if r["round"] < g})][-n:]
            out[e] = float(np.mean(past)) if past else 0.0
        return out

    def active(self, g: int) -> set:
        return {e for e in self.players if any(self.minutes.get(w, {}).get(e, 0) for w in range(g - 3, g))}

    def state_at(self, g: int) -> dict:
        """Your real position before the deadline of g: {'picks': {id: buy price}, 'bank', 'ft'}."""
        buy = {}
        for t in sorted(self.moves_made, key=lambda t: t["time"]):
            if t["event"] < g:
                buy[t["element_in"]] = t["element_in_cost"]
        cur = [r for r in self.history["current"] if r["event"] < g]
        chips = [c for c in self.history.get("chips", []) if c["event"] < g]
        return {"picks": {e: buy.get(e, self.price(e, 1)) for e in self.picks[g - 1]}, "bank": cur[-1]["bank"],
                "ft": squadmod.derive_free_transfers(cur, chips)}

    def sell(self, state: dict, g: int) -> dict:
        return {e: squadmod.sell_price(self.price(e, g), b) for e, b in state["picks"].items()}

    # -- outcomes -----------------------------------------------------------
    def team(self, ids, g: int) -> tuple:
        """XI, ordered bench, captain and vice chosen on projections made before g."""
        sc = self.proj(g)
        lu = valuation.lineup(self.players, sc, ids, g)
        xp = lambda p: -p["xp"]
        xi = [p["id"] for p in sorted(lu["xi"], key=xp)]
        cap = lu["captain"]
        return xi, [p["id"] for p in sorted(lu["bench"], key=xp)], cap, next(i for i in xi if i != cap)

    def score(self, ids, g: int) -> int:
        xi, bench, cap, vice = self.team(ids, g)
        pos = {e: self.players[e]["element_type"] for e in ids}
        return autosub_points(xi, bench, cap, vice, pos, self.points.get(g, {}), self.minutes.get(g, {}))

    # -- policies -----------------------------------------------------------
    def tool_moves(self, state: dict, g: int) -> list[tuple]:
        """The app's top-ranked transfer option (may be none, or include a points hit)."""
        key = (g, frozenset(state["picks"].items()), state["bank"], state["ft"])
        if key not in self._tool:
            season, sell_at = self, self.boot_at(g)

            class Client:
                def entry(_, t):
                    return {}

                def history(_, t):
                    return {"current": [{"event": g - 1, "bank": state["bank"], "event_transfers": 0}],
                            "chips": [{"name": c, "event": 1} for c in rules.CHIPS]}       # none left: transfers only

                def picks(_, t, gw):
                    return {"picks": [{"element": e, "position": i + 1} for i, e in enumerate(state["picks"])]}

                def transfers(_, t):
                    return [{"element_in": e, "element_in_cost": b, "element_out": 0, "element_out_cost": 0, "event": 0, "time": ""}
                            for e, b in state["picks"].items()]

            squadmod.OVERRIDES.update(bank=state["bank"], ft=state["ft"], made=None, planned=None)
            res = strategy._build((sell_at, season.fx, season.summ, g - 1), Client(), season.team_id, gw=g)
            self._tool[key] = [(m["out"], m["in"]) for m in res["strategies"][0]["moves"]]
        return self._tool[key]

    def moves(self, policy: str, state: dict, g: int) -> list[tuple]:
        if policy == "tool":
            return self.tool_moves(state, g)
        if policy == "form" and state["ft"] >= 1:
            price = {e: self.price(e, g) for e in self.players}
            m = form_transfer(set(state["picks"]), self.sell(state, g), state["bank"], self.players, price, self.form(g), self.active(g))
            return [m] if m else []
        return []

    def apply(self, state: dict, moves: list[tuple], g: int) -> tuple[dict, int]:
        """(state going into the next week, points hit paid now)."""
        picks, bank, sell = dict(state["picks"]), state["bank"], self.sell(state, g)
        for o, i in moves:
            bank += sell[o] - self.price(i, g)
            del picks[o]
            picks[i] = self.price(i, g)
        assert bank >= 0 and len(picks) == 15
        hit = rules.HIT_COST * max(0, len(moves) - state["ft"])
        ft = min(max(state["ft"] - len(moves), 0) + 1, rules.MAX_BANKED_FREE_TRANSFERS)
        return {"picks": picks, "bank": bank, "ft": max(ft, rules.FREE_TRANSFER_TOPUPS.get(g + 1, 0))}, hit


# ---- sections ----------------------------------------------------------------------------------------------------------
def captains(s: Season) -> None:
    last = s.ready
    haaland = next((e for e, p in s.players.items() if p["web_name"] == "Haaland"), None)
    for pool_name in ("own squad (15)", f"top {TOP_POOL} by points so far"):
        acc: dict[str, list] = {}
        for g in range(FIRST, last + 1):
            sc, form, pts = s.proj(g), s.form(g), s.points.get(g, {})
            if pool_name.startswith("own"):
                pool = s.picks[g]
            else:
                tot = {e: sum(r["total_points"] for r in rs if r["round"] < g) for e, rs in s.rows.items() if e in s.players}
                pool = sorted(tot, key=lambda e: (-tot[e], e))[:TOP_POOL]
            dear = max(pool, key=lambda e: (s.price(e, g), form.get(e, 0)))
            picks = {"tool (top xP)": max(pool, key=lambda e: sc[e].by_gw.get(g, 0)), "highest price": dear,
                     "best last-5 form": max(pool, key=lambda e: (form.get(e, 0), s.price(e, g))),
                     "Haaland if available": haaland if haaland in pool else dear}
            if pool_name.startswith("own"):
                made = json.loads(Path(glob.glob(str(config.CACHE_DIR / f"entry__{s.team_id}__event__{g}__picks*.json"))[0]).read_text())
                picks["your actual captain"] = next(p["element"] for p in made["data"]["picks"] if p["is_captain"])
            actual = sorted((pts.get(e, 0) for e in pool), reverse=True)
            for k, e in picks.items():
                acc.setdefault(k, []).append((pts.get(e, 0), pts.get(e, 0) >= actual[2], actual[0] - pts.get(e, 0), s.players[e]["web_name"]))
            acc.setdefault("pool average", []).append((float(np.mean(actual)), None, actual[0] - float(np.mean(actual)), ""))
        print(f"\n### Captain, pool = {pool_name}, GW{FIRST}-{last} (points not doubled)\n")
        print("| picker | mean pts | top-3 hits | mean regret | tool minus picker: mean (80% range), W/L |\n|---|---|---|---|---|")
        for k, v in acc.items():
            d = summarise([a[0] - b[0] for a, b in zip(acc["tool (top xP)"], v)])
            hits = "-" if v[0][1] is None else f"{sum(x[1] for x in v)}/{len(v)}"
            cmp_ = "-" if k == "tool (top xP)" else f"{d['mean']:+.2f} ({d['lo']:+.2f} to {d['hi']:+.2f}), {d['wins']}/{d['losses']}"
            print(f"| {k} | {np.mean([x[0] for x in v]):.2f} | {hits} | {np.mean([x[2] for x in v]):.2f} | {cmp_} |")
        print("tool picks: " + ", ".join(f"GW{g} {x[3]} {x[0]}" for g, x in zip(range(FIRST, last + 1), acc["tool (top xP)"])))


def per_decision(s: Season) -> None:
    """One week's move from your real squad, then both squads held still for H weeks."""
    res: dict = {}
    print("\n### Transfer decisions from your real squad at each deadline\n")
    print("| GW | FT | tool move (hit) | form move |\n|---|---|---|---|")
    for g in range(FIRST, s.ready + 1):
        state = s.state_at(g)
        mv = {p: s.moves(p, state, g) for p in ("roll", "tool", "form")}
        after = {p: s.apply(state, m, g) for p, m in mv.items()}
        text = lambda m: ", ".join(f"{s.players[o]['web_name']} > {s.players[i]['web_name']}" for o, i in m) or "-"
        print(f"| {g} | {state['ft']} | {text(mv['tool'])} ({after['tool'][1]}) | {text(mv['form'])} |")
        for h in (1, 3, 5):
            if g + h - 1 > s.ready:
                continue
            total = {p: sum(s.score(a["picks"], w) for w in range(g, g + h)) - hit for p, (a, hit) in after.items()}
            for a, b in (("tool", "roll"), ("form", "roll"), ("tool", "form")):
                res.setdefault((h, a, b), []).append(total[a] - total[b])
    print("\n| horizon | comparison | decisions | mean pts per decision (80% range) | W/L |\n|---|---|---|---|---|")
    for (h, a, b), d in sorted(res.items()):
        m = summarise(d)
        print(f"| {h} GW | {a} - {b} | {m['n']} | {m['mean']:+.2f} ({m['lo']:+.2f} to {m['hi']:+.2f}) | {m['wins']}/{m['losses']} |")


def season_replay(s: Season) -> None:
    """Follow one policy every week from a starting deadline, starting from your real squad then."""
    print(f"\n### Following a policy every week to GW{s.ready} (total points net of hits)\n")
    print("| from | roll | naive form | tool | tool transfers (hit pts) | your squads, same XI rule | your real score |\n|---|---|---|---|---|---|---|")
    for start in STARTS:
        total, hits, n = {}, 0, 0
        for policy in ("roll", "form", "tool"):
            state, total[policy] = s.state_at(start), 0
            for g in range(start, s.ready + 1):
                mv = s.moves(policy, state, g)
                state, hit = s.apply(state, mv, g)
                total[policy] += s.score(state["picks"], g) - hit
                if policy == "tool":
                    hits, n = hits + hit, n + len(mv)
        rows = [r for r in s.history["current"] if start <= r["event"] <= s.ready]
        mine = sum(s.score(s.picks[r["event"]], r["event"]) - r["event_transfers_cost"] for r in rows)
        real = sum(r["points"] - r["event_transfers_cost"] for r in rows)
        print(f"| GW{start} | {total['roll']} | {total['form']} | {total['tool']} | {n} ({hits}) | {mine} | {real} |")


def chips(s: Season) -> None:
    """Bench Boost and Triple Captain: what each week would have paid, and what "play it when no later week projects higher" got
    (the Planner's schedule for one chip, without its small field-ownership correction)."""
    weeks = list(range(FIRST, s.ready + 1))
    real, proj_now, chosen = {"bboost": [], "3xc": []}, {"bboost": [], "3xc": []}, {}
    for g in weeks:
        ids = s.picks[g]
        xi, bench, cap, vice = s.team(ids, g)
        pts, mins = s.points.get(g, {}), s.minutes.get(g, {})
        pos = {e: s.players[e]["element_type"] for e in ids}
        normal = autosub_points(xi, bench, cap, vice, pos, pts, mins)
        armband = cap if mins.get(cap, 0) else vice
        real["bboost"].append(sum(pts.get(e, 0) for e in ids) + pts.get(armband, 0) - normal)
        real["3xc"].append(pts.get(armband, 0) if mins.get(armband, 0) else 0)
        sc = s.proj(g, s.ready)
        for chip, out in proj_now.items():
            value = {}
            for w in range(g, s.ready + 1):
                lu = valuation.lineup(s.players, sc, ids, w)
                value[w] = (sum(p["xp"] for p in lu["bench"]) if chip == "bboost"
                            else max(p["xp"] for p in lu["xi"]))
            out.append(value[g])
            if chip not in chosen and value[g] >= max(value.values()):     # the Planner's call: play it in the best week left
                chosen[chip] = g
    print(f"\n### Chips, your squad each week, GW{FIRST}-{s.ready} (window treated as closing at GW{s.ready}; one decision per chip)\n")
    print("| chip | mean gain over all weeks | best week | the rule's week: gain | r, projected vs actual |\n|---|---|---|---|---|")
    for chip, v in real.items():
        g = chosen[chip]
        print(f"| {chip} | {np.mean(v):.1f} | GW{weeks[int(np.argmax(v))]}: {max(v)} | GW{g}: {v[g - FIRST]} "
              f"| {np.corrcoef(proj_now[chip], v)[0, 1]:+.2f} |")
    for chip, v in real.items():
        print(f"{chip} by week (projected/actual): " + ", ".join(f"GW{g} {p:.1f}/{a}" for g, p, a in zip(weeks, proj_now[chip], v)))


def main() -> None:
    logging.disable(logging.WARNING)
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    only = [f for f in (captains, per_decision, season_replay, chips) if f"--{f.__name__}" in sys.argv]      # default: all
    if args:
        team = int(args[0])
    else:
        found = glob.glob(str(config.CACHE_DIR / "entry__*__history*.json"))
        if len(found) != 1:
            raise SystemExit("give the team id: python scripts/decision_evidence.py <team_id>")
        team = int(Path(found[0]).name.split("__")[1])
    boot, fixtures, summaries, ready = service.load_ingested(db.connect())
    # no history exists for these, so the replay runs without them
    tiers.crowd_adjust = lambda boot, scores, gws: (scores, None)
    tiers.flow = lambda *a, **k: None
    rankmod.context = lambda *a, **k: None
    rankmod.annotate = lambda *a, **k: None
    s = Season(boot, fixtures, summaries, ready, team, config.CACHE_DIR)
    print(f"Decision backtest, GW{FIRST}-{ready}. model cs_scale {model.Params().cs_scale}, pen_xg90 {model.Params().pen_xg90}")
    for section in only or (captains, per_decision, season_replay, chips):
        section(s)


if __name__ == "__main__":
    main()

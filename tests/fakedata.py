"""Synthetic, API-shaped data (field names mirror the real FPL API) for offline tests/demo.
Replace/augment with real captures from scripts/capture_fixtures.py."""
import random

POS_COUNTS = {1: 2, 2: 5, 3: 5, 4: 3}
N_TEAMS = 8


def make_bootstrap(current=13):
    rnd = random.Random(7)
    teams = [{"id": t, "name": f"Team {t}", "short_name": f"T{t:02d}"} for t in range(1, N_TEAMS + 1)]
    elements, pid = [], 1
    for t in range(1, N_TEAMS + 1):
        for pos, n in POS_COUNTS.items():
            for _ in range(n):
                q = rnd.random()                       # latent quality
                mins = rnd.choice([1200, 1100, 900, 600, 200])
                n90 = mins / 90
                atk = {1: 0, 2: .06, 3: .18, 4: .35}[pos] * (0.5 + q)
                cost = int({1: 45, 2: 45, 3: 55, 4: 65}[pos] + q * 60)
                elements.append({
                    "id": pid, "web_name": f"P{pid}", "team": t, "element_type": pos,
                    "now_cost": cost, "cost_change_start": rnd.choice([-2, 0, 0, 3]),
                    "minutes": mins, "status": "a", "news": "",
                    "chance_of_playing_next_round": None,
                    "form": f"{2 + q * 6:.1f}", "points_per_game": f"{2 + q * 5:.1f}",
                    "selected_by_percent": f"{q * 30:.1f}",
                    "expected_goals": f"{atk * .7 * n90:.2f}", "expected_assists": f"{atk * .4 * n90:.2f}",
                    "expected_goal_involvements": f"{atk * 1.1 * n90:.2f}",
                    "expected_goals_conceded": f"{(1.6 - q * .8) * n90:.2f}"})
                pid += 1
    events = [{"id": g, "name": f"Gameweek {g}", "finished": g < current,
               "data_checked": g < current, "is_current": g == current, "is_next": g == current + 1,
               "deadline_time": "2026-12-05T11:00:00Z"} for g in range(1, 39)]
    return {"elements": elements, "teams": teams, "events": events}


def make_fixtures(current=13, gws=10):
    fx, fid = [], 1
    for g in range(1, current + gws):
        order = list(range(1, N_TEAMS + 1))
        random.Random(g).shuffle(order)
        for i in range(0, N_TEAMS, 2):
            h, a = order[i], order[i + 1]
            fx.append({"id": fid, "event": g, "team_h": h, "team_a": a, "finished": g < current,
                       "team_h_difficulty": 2 + (a % 4), "team_a_difficulty": 2 + (h % 4)})
            fid += 1
    return fx


def make_summary(boot, pid, current=13):
    p = next(e for e in boot["elements"] if e["id"] == pid)
    rows = [{"round": r, "fixture": r * 1000 + pid, "was_home": r % 2 == 0, "minutes": 90 if p["minutes"] > 800 else 30,
             "total_points": 4, "expected_goal_involvements": "0.3", "expected_goals": "0.2", "expected_assists": "0.1",
             "goals_scored": 0, "assists": 0, "bonus": 0, "saves": 0, "yellow_cards": 0, "defensive_contribution": 4, "expected_goals_conceded": "1.0"}
            for r in range(1, current + 1)]
    return {"history": rows, "fixtures": [], "history_past": []}


def pick_squad(boot):
    """A legal 15: first players per position spread across teams (<=3 per team)."""
    chosen, per_team = [], {}
    for pos, n in POS_COUNTS.items():
        got = 0
        for p in boot["elements"]:
            if p["element_type"] == pos and per_team.get(p["team"], 0) < 3 and got < n and p["id"] not in chosen:
                if (pos == 1 and p["team"] > 2) or pos != 1:
                    chosen.append(p["id"]); per_team[p["team"]] = per_team.get(p["team"], 0) + 1; got += 1
    return chosen


def make_entry_data(boot, current=13, bank=7, transfers_made=None, chips=None, pending=None):
    squad = pick_squad(boot)
    history = {"current": [{"event": g, "bank": bank, "value": 1000, "event_transfers": (transfers_made or {}).get(g, 0),
                            "event_transfers_cost": 0, "points": 50} for g in range(1, current + 1)],
               "past": [], "chips": chips or []}
    picks = {"active_chip": None, "automatic_subs": [],
             "entry_history": {"points": 50, "event_transfers": 0, "event_transfers_cost": 0, "points_on_bench": 4,
                               "rank": 1000, "overall_rank": 5000, "total_points": 650, "bank": bank, "value": 1000},
             "picks": [
        {"element": e, "position": i + 1, "multiplier": 1, "is_captain": i == 8, "is_vice_captain": i == 9}
        for i, e in enumerate(squad)]}
    transfers = list(pending or [])
    return {"entry": {"player_first_name": "Test", "player_last_name": "Manager"},
            "history": history, "picks": picks, "transfers": transfers}


class FakeResponse:
    def __init__(self, data, status=200):
        self._d, self.status_code = data, status

    def json(self):
        if self._d is None:
            raise ValueError("html")
        return self._d


class FakeSession:
    """Routes API paths to payloads; counts calls."""
    def __init__(self, routes):
        self.routes, self.headers, self.calls = routes, {}, []

    def get(self, url, timeout=None):
        path = url.split("/api/", 1)[1]
        self.calls.append(path)
        if path not in self.routes:
            return FakeResponse({}, 404)
        v = self.routes[path]
        return v() if callable(v) else FakeResponse(v)


def routes_for(boot, fixtures, entry_data, team_id=1, current=13):
    r = {"bootstrap-static/": boot, "fixtures/": fixtures,
         f"entry/{team_id}/": entry_data["entry"],
         f"entry/{team_id}/history/": entry_data["history"],
         f"entry/{team_id}/event/{current}/picks/": entry_data["picks"],
         f"entry/{team_id}/transfers/": entry_data["transfers"]}
    for e in boot["elements"]:
        r[f"element-summary/{e['id']}/"] = make_summary(boot, e["id"], current)
    return r

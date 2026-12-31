"""The team you really set on FPL. FPL hides it until the deadline, so you type or paste the names once and every page uses it.

parse() reads the names, build() turns fifteen players into this gameweek's transfers, chip and lineup, and the four deadline
ticks (transfers, captain, bench, chip) record what you have already done on FPL. All of it lives in the saved state next to the plan.
"""
from __future__ import annotations

import difflib
import re
import unicodedata

from . import planner

ITEMS = ("transfers", "captain", "bench", "chip")
POS = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}
NEED = {"GK": 2, "DEF": 5, "MID": 5, "FWD": 3}
START = {"GK": (1, 1), "DEF": (3, 5), "MID": (2, 5), "FWD": (1, 3)}
_LETTERS = str.maketrans({"ø": "o", "ł": "l", "đ": "d", "ð": "d", "æ": "ae", "œ": "oe", "ß": "ss", "ı": "i", "þ": "th", "'": "", "’": "", "-": " ", ".": " "})


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower().translate(_LETTERS))
    return " ".join("".join(c for c in s if not unicodedata.combining(c)).split())


def _candidates(name: str, club: str, index: list[tuple]) -> tuple[list[dict], bool]:
    """(players matching a typed name, from the strictest reading that finds anybody; whether that was only a guess at a misspelling)."""
    rules = (lambda w, l, f: name == w, lambda w, l, f: name in (l, f), lambda w, l, f: name in (w.split()[-1:] + l.split()),
             lambda w, l, f: len(name) >= 3 and (w.startswith(name) or l.startswith(name)), lambda w, l, f: len(name) >= 4 and name in f)
    for ok in rules:
        got = [e for w, l, f, c, e in index if ok(w, l, f) and (not club or club == c)]
        if got:
            return got, False
    near = set(difflib.get_close_matches(name, {w for w, *_ in index} | {l for _, l, *_ in index}, n=4, cutoff=0.78))
    return [e for w, l, f, c, e in index if (w in near or l in near) and (not club or club == c)], True


def parse(text: str, boot: dict, mine: set[int]) -> dict:
    """{"rows": [{"raw", "id", "sure", "options"}], "c", "v"} from names separated by commas or new lines.
    `mine`: players already in your squad or plan, preferred when a name fits several."""
    teams = {t["id"]: t["short_name"] for t in boot["teams"]}
    index = [(_norm(e["web_name"]), _norm(e.get("second_name") or ""), _norm(f"{e.get('first_name') or ''} {e.get('second_name') or ''}"),
              teams[e["team"]].lower(), e) for e in boot["elements"]]
    clubs = {c.lower() for c in teams.values()}
    own = lambda e: float(e.get("selected_by_percent") or 0)
    rows, armband = [], {}
    for part in re.split(r"[\n,;|]+", text[:4000]):
        part = re.sub(r"^\s*(?:(?:starting|starters?|xi|bench|subs?|substitutes|goalkeepers?|gkp?|def(?:enders)?|mid(?:fielders)?|fwd|forwards?)\s*\d*\s*:|\d+[.)])\s*", "", part, flags=re.I)
        club, key = "", None
        for tag in re.findall(r"\(([^)]*)\)", part):
            t = tag.strip().lower()
            if t in ("c", "captain"):
                key = "c"
            elif t in ("v", "vc", "vice", "vice captain", "vice-captain"):
                key = "v"
            elif t in clubs:
                club = t
        raw = re.sub(r"\([^)]*\)", " ", part).strip(" :-")
        name = _norm(raw)
        if not name or name in ("bench", "starting", "xi", "subs", "team"):
            continue
        got, guess = _candidates(name, club, index)
        got = sorted(got, key=lambda e: (e["id"] not in mine, -own(e)))
        top = got[0] if got else None
        sure = bool(top) and not guess and (len(got) == 1 or (top["id"] in mine) > (got[1]["id"] in mine) or (own(top) >= 5 and own(top) >= 5 * own(got[1])))
        if top and key:
            armband[key] = top["id"]
        rows.append({"raw": raw, "id": top["id"] if top else None, "sure": sure,
                     "options": [{"id": e["id"], "name": e["web_name"], "team": teams[e["team"]], "pos": POS[e["element_type"]],
                                  "price": e["now_cost"] / 10} for e in got[:6]]})
    return {"rows": rows[:30], "c": armband.get("c"), "v": armband.get("v")}


def build(squad, boot: dict, state: dict, ids: list[int], c: int, v: int, chip: str | None, drop_later: bool = False) -> dict:
    """The new saved state with these fifteen (first eleven start, then the bench in order) as your side for the next gameweek.
    Raises ValueError with a plain reason when FPL would not allow it."""
    players, gw = {e["id"]: e for e in boot["elements"]}, squad.next_gw
    if len(ids) != 15 or len(set(ids)) != 15 or any(i not in players for i in ids):
        raise ValueError(f"A squad is 15 different players; this is {len(set(ids) & set(players))}")
    pos = {i: POS[players[i]["element_type"]] for i in ids}
    for k, n in NEED.items():
        if (have := sum(1 for i in ids if pos[i] == k)) != n:
            raise ValueError(f"A squad needs {n} {k}; this has {have}")
    xi, bench = ids[:11], sorted(ids[11:], key=lambda i: pos[i] != "GK")        # the spare keeper always sits first; the rest keep their order
    for k, (lo, hi) in START.items():
        if not lo <= (have := sum(1 for i in xi if pos[i] == k)) <= hi:
            raise ValueError(f"The first eleven names start: {have} {k} is not a formation FPL allows")
    if c not in xi or v not in xi or c == v:
        raise ValueError("Choose a captain and a different vice-captain from the eleven who start")
    sells = {p.element: p.sell_price for p in squad.picks}
    moves = []
    for k in NEED:
        out = [i for i in sells if i not in pos and POS[players[i]["element_type"]] == k]
        new = [i for i in ids if i not in sells and pos[i] == k]
        moves += [{"gw": gw, "out": o, "in": i, "got": sells[o], "paid": players[i]["now_cost"]} for o, i in zip(out, new)]
    _allow_for_price_moves(moves, squad.bank, players)
    plan = state.get("plan") or {}
    later = [t for t in planner.coming(plan.get("transfers"), gw + 1)]
    half = lambda g: int(g) >= 20
    chips = [x for x in planner.coming(plan.get("chips"), gw + 1) if x.get("chip") != chip or half(x["gw"]) != half(gw)]
    chips += [{"gw": gw, "chip": chip}] if chip else []
    planner.simulate(squad, players, moves, gw, [x for x in chips if int(x["gw"]) == gw])
    try:
        planner.simulate(squad, players, moves + later, gw, chips)
    except planner.PlanError as e:
        if not drop_later:
            raise LaterPlans(f"Your plans for later gameweeks no longer fit this team ({e})") from None
        later = []
    lineup = {g: x for g, x in (state.get("lineup") or {}).items() if str(g).isdigit() and int(g) > gw}
    lineup[str(gw)] = {"xi": xi, "bench": bench, "c": c, "v": v, "pos": {str(i): pos[i] for i in ids}, "pin": True}
    return {"plan": {"transfers": moves + later, "chips": chips}, "lineup": lineup,
            "checks": {"gw": gw, "done": list(ITEMS), "actual": True}}


class LaterPlans(ValueError):
    pass


def _allow_for_price_moves(moves: list[dict], bank: int, players: dict) -> None:
    """You may have bought before a price rise or sold before a fall this gameweek. If today's prices put the team over budget,
    use the earlier ones, but never by more than those players really moved."""
    over = -(bank + sum(m["got"] - m["paid"] for m in moves))
    for m in moves:
        for key, pid, sign in (("paid", m["in"], -1), ("got", m["out"], 1)):
            moved = players[pid].get("cost_change_event") or 0
            step = min(max(over, 0), max(moved * -sign, 0))
            m[key] += sign * step
            over -= step


def _week(state: dict, gw: int) -> dict:
    """What each tick stands for, so a tick can be dropped when that part of your team changes in the app."""
    plan, line = state.get("plan") or {}, (state.get("lineup") or {}).get(str(gw)) or {}
    mine = lambda rows: [r for r in rows or [] if isinstance(r, dict) and str(r.get("gw")) == str(gw)]
    return {"transfers": sorted((str(t.get("out")), str(t.get("in"))) for t in mine(plan.get("transfers"))),
            "captain": (line.get("c"), line.get("v")), "bench": (sorted(line.get("xi") or []), line.get("bench")),
            "chip": [c.get("chip") for c in mine(plan.get("chips"))]}


def keep_checks(old: dict, new: dict) -> dict | None:
    """The ticks that still hold after a save."""
    ch = old.get("checks")
    if not ch:
        return None
    a, b = _week(old, ch["gw"]), _week(new, ch["gw"])
    done = [k for k in ch["done"] if a[k] == b[k]]
    return {"gw": ch["gw"], "done": done, "actual": bool(ch.get("actual")) and all(a[k] == b[k] for k in ITEMS)}


def checks(state: dict, gw: int) -> dict:
    ch = state.get("checks") or {}
    return ch if ch.get("gw") == gw else {"gw": gw, "done": [], "actual": False}


def fielded(squad, state: dict, players: dict) -> set[int]:
    """Everyone in your side for the next gameweek, with the moves you planned."""
    ids = {k.element for k in squad.picks}
    for t in (state.get("plan") or {}).get("transfers") or []:
        if isinstance(t, dict) and str(t.get("gw")) == str(squad.next_gw) and t.get("out") in ids and t.get("in") in players:
            ids = ids - {t["out"]} | {t["in"]}
    return ids



"""Load a manager's squad from public endpoints and derive free transfers + bank.

Squad = picks of the current gameweek + any transfers already made for the next gameweek.
Free transfers are derived from history (see derive_free_transfers); override manually if wrong.
"""
from __future__ import annotations

import json

from dataclasses import dataclass, field

from . import rules


@dataclass
class Pick:
    element: int
    position: int          # 1-15 squad slot
    is_captain: bool = False
    is_vice: bool = False
    sell_price: int = 0    # tenths of £m


@dataclass
class Squad:
    team_id: int
    manager: str
    picks_gw: int
    next_gw: int
    picks: list[Pick]
    bank: int                       # tenths of £m
    free_transfers: int             # still available for next_gw after pending transfers
    pending_transfers: int
    chips_used: list[dict] = field(default_factory=list)
    bank_source: str = "history"
    ft_source: str = "derived"


def gw_context(events: list[dict]) -> tuple[int, int]:
    """(current_gw, next_gw). current = is_current else last finished."""
    cur = next((e["id"] for e in events if e.get("is_current")), None)
    if cur is None:
        fin = [e["id"] for e in events if e.get("finished")]
        cur = max(fin, default=0)
    nxt = next((e["id"] for e in events if e.get("is_next")), cur + 1)
    return cur, nxt


def derive_free_transfers(current: list[dict], chips: list[dict],
                          cap: int = rules.MAX_BANKED_FREE_TRANSFERS,
                          topups: dict[int, int] | None = None) -> int:
    """Free transfers available entering the gameweek after the last row in `current`.

    Rules encoded: GW1 transfers are unlimited; entering GW2 you have 1. Each GW you use
    transfers, keep the rest, gain 1, capped. A wildcard / free hit GW leaves the count unchanged (no gain). Unknown
    manager history before their first GW is treated as no transfers made.
    """
    topups = topups if topups is not None else rules.FREE_TRANSFER_TOPUPS
    if not current:
        return 1
    chip_by_gw = {c["event"]: c["name"] for c in chips}
    rows = {r["event"]: r for r in current}
    last = max(rows)
    ft = 1  # entering GW2
    for gw in range(2, last + 1):
        made = rows[gw]["event_transfers"] if gw in rows else 0
        if chip_by_gw.get(gw) in ("wildcard", "freehit"):
            pass                       # chip week: transfers cost nothing and no extra free transfer is earned
        else:
            ft = min(max(ft - made, 0) + 1, cap)
        if gw + 1 in topups:
            ft = max(ft, min(topups[gw + 1], cap))
    return ft


def sell_price(now_cost: int, buy_cost: int) -> int:
    """FPL sells at purchase price plus half of any profit (rounded down); losses are full."""
    return now_cost if now_cost <= buy_cost else buy_cost + (now_cost - buy_cost) // 2


# manual bank (tenths) / free transfers from Settings, and transfers already confirmed on FPL for the coming gameweek
# ("made": {"team", "gw", "transfers": [{"out", "in"}]}); FPL only publishes those after the deadline. Applies app-wide.
OVERRIDES: dict = {"bank": None, "ft": None, "made": None, "planned": None}   # planned: chip weeks and transfers saved in your plan


def stamp() -> str:
    """Changes whenever a manual override does: part of every cache key whose answer depends on your squad."""
    return json.dumps(OVERRIDES, sort_keys=True)


def apply_made(picks, bank: int, players: dict, made: dict | None, team_id: int, nxt: int) -> tuple[int, int]:
    """Apply self-reported transfers to the squad in place. Returns (bank, number applied). Entries for another team or an
    older gameweek, and moves FPL has since published, are ignored."""
    if not made or made.get("team") != team_id or made.get("gw") != nxt:
        return bank, 0
    n = 0
    for m in made["transfers"]:
        p = next((p for p in picks if p.element == m["out"]), None)
        if p is None or m["in"] not in players or any(q.element == m["in"] for q in picks):
            continue
        cost = players[m["in"]]["now_cost"]
        bank += p.sell_price - cost
        p.element, p.sell_price, p.is_captain, p.is_vice = m["in"], cost, False, False
        n += 1
    return bank, n


def load_squad(client, team_id: int, boot: dict, bank_override: int | None = None,
               ft_override: int | None = None, use_overrides: bool = True) -> Squad:
    if use_overrides:
        bank_override = OVERRIDES["bank"] if bank_override is None else bank_override
        ft_override = OVERRIDES["ft"] if ft_override is None else ft_override
    cur, nxt = gw_context(boot["events"])
    if cur < 1:
        raise ValueError("No gameweek has started yet; nothing to load.")
    entry = client.entry(team_id)
    hist = client.history(team_id)
    picks_resp = client.picks(team_id, cur)
    transfers = client.transfers(team_id)
    players = {e["id"]: e for e in boot["elements"]}

    picks = [Pick(p["element"], p["position"], p.get("is_captain", False), p.get("is_vice_captain", False))
             for p in picks_resp["picks"]]

    pending = [t for t in transfers if t["event"] == nxt]
    bank = hist["current"][-1]["bank"] if hist["current"] else 1000
    for t in pending:
        bank += t["element_out_cost"] - t["element_in_cost"]
        for p in picks:
            if p.element == t["element_out"]:
                p.element, p.is_captain, p.is_vice = t["element_in"], False, False
    # latest purchase price per player (transfers are chronological)
    buy = {}
    for t in sorted(transfers, key=lambda t: t["time"]):
        buy[t["element_in"]] = t["element_in_cost"]
    for p in picks:
        el = players.get(p.element)
        if el:
            b = buy.get(p.element, el["now_cost"] - el.get("cost_change_start", 0))
            p.sell_price = sell_price(el["now_cost"], b)
    n_made = 0
    if use_overrides:
        bank, n_made = apply_made(picks, bank, players, OVERRIDES.get("made"), team_id, nxt)

    derived = derive_free_transfers(hist["current"], hist.get("chips", []))
    ft = derived if ft_override is None else ft_override
    return Squad(
        team_id=team_id,
        manager=f'{entry.get("player_first_name", "")} {entry.get("player_last_name", "")}'.strip(),
        picks_gw=cur, next_gw=nxt, picks=picks,
        bank=bank if bank_override is None else bank_override,
        free_transfers=max(ft - (0 if ft_override is not None else len(pending) + n_made), 0),
        pending_transfers=len(pending) + n_made,
        chips_used=hist.get("chips", []),
        bank_source="manual" if bank_override is not None else "history",
        ft_source="manual" if ft_override is not None else "derived",
    )

"""Transfer planner: apply a list of planned transfers across future gameweeks.

A plan is [{"gw": 16, "out": <element id>, "in": <element id>}, ...]. A transfer made in GW g applies
from GW g onwards. Free transfers roll (+1 per GW, banked up to the cap) and each transfer beyond the
free ones costs a 4-point hit. Prices are held at today's values (no price-change forecast yet), so a
bought player's sell price is what you paid for him.
"""
from __future__ import annotations

from . import rules


class PlanError(ValueError):
    pass


def simulate(squad, players: dict[int, dict], transfers: list[dict], nxt: int,
             cap: int = rules.MAX_BANKED_FREE_TRANSFERS):
    """Returns (states, ledger). states[gw] = {"picks": {element: sell_price}, "bank": tenths}
    after that GW's transfers; ledger[i] describes GW nxt+i."""
    picks = {p.element: p.sell_price for p in squad.picks}
    bank, ft = squad.bank, squad.free_transfers
    by_gw: dict[int, list[dict]] = {}
    for t in transfers:
        try:
            g, o, i = int(t["gw"]), int(t["out"]), int(t["in"])
        except (KeyError, TypeError, ValueError):
            raise PlanError("Malformed transfer") from None
        if not nxt <= g <= 38:
            raise PlanError(f"Transfers can only be planned for GW{nxt}-38")
        by_gw.setdefault(g, []).append({"gw": g, "out": o, "in": i})
    states, ledger = {}, []
    for g in range(nxt, 39):
        moves = by_gw.get(g, [])
        for m in moves:
            o, i = m["out"], m["in"]
            if o not in picks:
                raise PlanError(f"{_n(players, o)} is not in your squad in GW{g}")
            if i in picks:
                raise PlanError(f"{_n(players, i)} is already in your squad")
            if i not in players or players[i]["element_type"] != players[o]["element_type"]:
                raise PlanError("Replacement must play the same position")
            new_bank = bank + picks[o] - players[i]["now_cost"]
            if new_bank < 0:
                raise PlanError(f"Not enough budget for {_n(players, i)} in GW{g} (short £{-new_bank / 10:.1f}m)")
            after = {k: v for k, v in picks.items() if k != o}
            team = players[i]["team"]
            if sum(1 for k in after if players[k]["team"] == team) >= rules.MAX_PER_TEAM:
                raise PlanError(f"Max {rules.MAX_PER_TEAM} players per club (GW{g})")
            picks = after
            picks[i] = players[i]["now_cost"]
            bank = new_bank
        n = len(moves)
        hit = rules.HIT_COST * max(0, n - ft)
        ledger.append({"gw": g, "moves": moves, "ft_before": ft, "transfers": n, "hit": hit, "bank": bank / 10})
        ft = min(max(ft - n, 0) + 1, cap)
        states[g] = {"picks": dict(picks), "bank": bank}
    return states, ledger


def _n(players, pid):
    return players.get(pid, {}).get("web_name", f"#{pid}")

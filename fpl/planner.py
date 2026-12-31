"""Transfer + chip planner: apply planned transfers and chips across future gameweeks.

A plan is transfers [{"gw": 16, "out": <element id>, "in": <element id>}] plus chips [{"gw": 16, "chip": "wildcard"}].
A transfer made in GW g applies from GW g onwards. Free transfers roll (+1 per GW, banked up to the cap) and each
transfer beyond the free ones costs a 4-point hit.
Chips: wildcard / freehit make that GW's transfers free (no hit; saved free transfers are kept but none is earned); a free hit squad
reverts after its gameweek; bboost / 3xc change scoring only (handled by the caller).
Prices are held at today's values, so a bought player's sell price is what you paid for him. A transfer you entered as already made
carries its own prices (tenths): "got" for the player sold and "paid" for the one bought.
"""
from __future__ import annotations

from . import chips as chipmod, rules


class PlanError(ValueError):
    pass


def coming(rows: list[dict] | None, nxt: int) -> list[dict]:
    """A saved plan without the gameweeks already played: those moves are on FPL (or were never made), so they plan nothing."""
    def past(r):
        try:
            return 1 <= int(r["gw"]) < nxt
        except (KeyError, TypeError, ValueError):
            return False                        # malformed: validation reports it
    return [r for r in rows or [] if not past(r)]


def _agreed(then: int | None, now: int) -> int:
    """The price of a transfer already made on FPL, which later price changes do not touch (within reason: 0.5m); else today's."""
    return then if then is not None and abs(then - now) <= 5 else now


def _n(players, pid):
    return players.get(pid, {}).get("web_name", f"#{pid}")


def validate_chips(chips: list[dict], chips_used: list[dict], nxt: int) -> dict[int, str]:
    """{gw: chip}; raises PlanError on unknown chip, bad GW, second chip in a GW, or chip already used that half."""
    by_gw: dict[int, str] = {}
    used = list(chips_used)
    for c in sorted(chips, key=lambda c: int(c["gw"])):
        try:
            g, name = int(c["gw"]), c["chip"]
        except (KeyError, TypeError, ValueError):
            raise PlanError("Malformed chip") from None
        if name not in rules.CHIPS:
            raise PlanError(f"Unknown chip {name}")
        if not nxt <= g <= 38:
            raise PlanError(f"Chips can only be planned for GW{nxt}-38")
        if g in by_gw:
            raise PlanError(f"Only one chip per gameweek (GW{g})")
        if name not in chipmod.available_chips(used, g):
            raise PlanError(f"{chipmod.LABELS[name]} is not available in GW{g} (already used or planned this half)")
        by_gw[g] = name
        used.append({"name": name, "event": g})
    return by_gw


def simulate(squad, players: dict[int, dict], transfers: list[dict], nxt: int, chips: list[dict] | None = None,
             cap: int = rules.MAX_BANKED_FREE_TRANSFERS):
    """Returns (states, ledger).
    states[gw] = {"picks": {element: sell_price}, "bank": tenths, "carry": {"picks", "bank"}} where picks is the
    squad playing that GW and carry is what continues to the next GW (differs only after a Free Hit).
    ledger[i] describes GW nxt+i."""
    chip_at = validate_chips(chips or [], squad.chips_used, nxt)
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
        by_gw.setdefault(g, []).append({"gw": g, "out": o, "in": i, **{k: t[k] for k in ("got", "paid") if isinstance(t.get(k), int)}})
    states, ledger = {}, []
    for g in range(nxt, 39):
        moves = by_gw.get(g, [])
        chip = chip_at.get(g)
        free_chip = chip in ("wildcard", "freehit")
        cur, cur_bank = dict(picks), bank
        for m in moves:
            o, i = m["out"], m["in"]
            if o not in cur:
                raise PlanError(f"{_n(players, o)} is not in your squad in GW{g}")
            if i in cur:
                raise PlanError(f"{_n(players, i)} is already in your squad")
            if i not in players or players[i]["element_type"] != players[o]["element_type"]:
                raise PlanError("Replacement must play the same position")
            paid = _agreed(m.get("paid"), players[i]["now_cost"])
            new_bank = cur_bank + _agreed(m.get("got"), cur[o]) - paid
            after = {k: v for k, v in cur.items() if k != o}
            team = players[i]["team"]
            cur = after
            cur[i] = paid
            cur_bank = new_bank
        if moves:             # FPL checks the squad after all of a GW's transfers, so their order does not matter
            label = chipmod.LABELS[chip] + " squad" if free_chip else "Squad"
            if cur_bank < 0:
                raise PlanError(f"{label} is £{-cur_bank / 10:.1f}m over budget in GW{g}")
            counts: dict[int, int] = {}
            for k in cur:
                counts[players[k]["team"]] = counts.get(players[k]["team"], 0) + 1
            if max(counts.values()) > rules.MAX_PER_TEAM:
                raise PlanError(f"Max {rules.MAX_PER_TEAM} players per club (GW{g})")
        n = len(moves)
        hit = 0 if free_chip else rules.HIT_COST * max(0, n - ft)
        ledger.append({"gw": g, "moves": moves, "chip": chip, "ft_before": ft, "transfers": n, "hit": hit,
                       "bank": cur_bank / 10})
        if not free_chip:          # official rule: after a Wildcard or Free Hit you keep exactly the saved transfers you had
            ft = min(max(ft - n, 0) + 1, cap)
        carry = {"picks": dict(picks), "bank": bank} if chip == "freehit" else {"picks": dict(cur), "bank": cur_bank}
        states[g] = {"picks": cur, "bank": cur_bank, "carry": carry}
        picks, bank = carry["picks"], carry["bank"]
    return states, ledger

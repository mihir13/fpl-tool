"""Fixture difficulty grid: every club x upcoming gameweeks, with your clubs pinned to the top."""
from __future__ import annotations

from . import difficulty
from .pitch import team_fixtures
from .squad import gw_context, load_squad


def build(conn_data, client, team_id: int | None, start: int | None = None, n: int = 8) -> dict:
    boot, fixtures, _summaries, _ready = conn_data
    ctx = difficulty.context(boot, fixtures, _summaries, gw_context(boot["events"])[1])
    tt = difficulty.team_table(boot, fixtures, _summaries, ctx.as_of)
    tid_of = {t["short_name"]: t["id"] for t in boot["teams"]}
    _cur, nxt = gw_context(boot["events"])
    start = start or nxt
    if not 1 <= start <= 38:
        raise ValueError("start must be 1-38")
    gws = list(range(start, min(38, start + max(1, min(n, 38))) ))
    teams = {t["id"]: t for t in boot["teams"]}
    players = {e["id"]: e for e in boot["elements"]}
    ev = {e["id"]: e for e in boot["events"]}
    mine: dict[int, int] = {}
    if team_id:
        for pk in load_squad(client, team_id, boot).picks:
            t = players[pk.element]["team"]
            mine[t] = mine.get(t, 0) + 1
    per_gw = {g: team_fixtures(fixtures, teams, g) for g in gws}
    rows = []
    for tid, t in teams.items():
        cells = []
        for g in gws:
            fl = per_gw[g].get(tid, [])
            cells.append([{"opp": f["opp"], "home": f["home"], "fdr": f["fdr"],
                           **difficulty.match(ctx, tt, tid, tid_of[f["opp"]], f["home"])} for f in fl])
        fdrs = [c["fdr"] for cell in cells for c in cell if c["fdr"]]
        mdrs = [c["mdr"] for cell in cells for c in cell]
        rows.append({"team": tid, "name": t["name"], "short": t["short_name"], "mine": mine.get(tid, 0),
                     "cells": cells, "mavg": round(sum(mdrs) / len(mdrs), 2) if mdrs else None, **tt[tid],
                     "avg": round(sum(fdrs) / len(fdrs), 2) if fdrs else None,
                     "blanks": sum(1 for c in cells if not c), "doubles": sum(1 for c in cells if len(c) > 1)})
    rows.sort(key=lambda r: (-r["mine"], r["name"]))
    return {"start": start, "gws": [{"gw": g, "deadline": ev[g]["deadline_time"]} for g in gws], "rows": rows}

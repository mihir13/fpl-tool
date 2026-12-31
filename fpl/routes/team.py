"""Your team: the squad for any gameweek, your saved plan and lineup, what you made on FPL, settings and phone alerts."""
from __future__ import annotations

import json

import requests
from fastapi import Body, HTTPException

from .. import alerts, config, db, home, myteam, pitch, planner, players, service, squad as squadmod, transfers as transfersmod
from ..client import FPLError
from ..squad import gw_context


def register(app, w) -> None:
    @app.get("/api/home")
    def api_home(team_id: str | None = None, full: bool = False):
        saved = w.state(w.team(team_id)) if (team_id or config.TEAM_ID) else {}
        return w.call(home.build, team_id, last_ingest=db.get_meta(w.conn, "last_ingest"), light=not full,
                          saved=saved)

    @app.get("/api/pitch")
    def api_pitch(gw: int | None = None, team_id: str | None = None):
        return w.call(pitch.build, team_id, gw)

    @app.post("/api/pitch")
    def api_pitch_plan(body: dict = Body(...), team_id: str | None = None):
        return w.call(pitch.build, team_id, body.get("gw"), body.get("transfers") or [], body.get("chips") or [])

    @app.get("/api/settings")
    def api_settings(team_id: str | None = None):
        tid = team_id or config.TEAM_ID
        out = {"team_id": tid or "", "overrides": {"bank": None if squadmod.OVERRIDES["bank"] is None else squadmod.OVERRIDES["bank"] / 10,
                                                   "ft": squadmod.OVERRIDES["ft"]},
               "last_ingest": db.get_meta(w.conn, "last_ingest"),
               "last_price_ingest": db.get_meta(w.conn, "last_price_ingest"),
               "ready_gw": db.get_meta(w.conn, "ready_gw", 0), "derived": None}
        if tid:
            try:
                boot = service.load_ingested(w.conn)[0]
                sq = squadmod.load_squad(w.client, w.tid(tid), boot, use_overrides=False)
                out["derived"] = {"bank": sq.bank / 10, "ft": sq.free_transfers, "next_gw": sq.next_gw}
            except (service.NoDataError, FPLError, ValueError):
                pass
        return out

    @app.post("/api/settings")
    def api_settings_set(body: dict = Body(...)):
        bank, ft = body.get("bank"), body.get("ft")
        try:
            bank = None if bank in (None, "") else round(float(bank) * 10)
            ft = None if ft in (None, "") else int(ft)
        except (TypeError, ValueError):
            raise HTTPException(400, "bank must be a number and free transfers a whole number")
        if bank is not None and not 0 <= bank <= 1000:
            raise HTTPException(400, "bank must be between 0 and 100 (£m)")
        if ft is not None and not 0 <= ft <= 5:
            raise HTTPException(400, "free transfers must be 0-5")
        squadmod.OVERRIDES.update(bank=bank, ft=ft)
        db.set_meta(w.conn, "overrides", {"bank": bank, "ft": ft})
        return {"ok": True}

    def _made(conn_data, client, tid):
        boot = conn_data[0]
        names = {e["id"]: e["web_name"] for e in boot["elements"]}
        nxt = squadmod.gw_context(boot["events"])[1]
        m = squadmod.OVERRIDES.get("made")
        moves = m["transfers"] if m and m["team"] == tid and m["gw"] == nxt else []
        return {"gw": nxt, "moves": [dict(x, out_name=names.get(x["out"]), in_name=names.get(x["in"])) for x in moves]}

    @app.get("/api/made")
    def api_made(team_id: str | None = None):
        return w.call(_made, team_id)

    @app.post("/api/made")
    def api_made_set(body: dict = Body(...), team_id: str | None = None):
        """Record transfers already confirmed on FPL for the coming gameweek ({"gw", "transfers"}), or {"clear": true}."""
        def go(conn_data, client, tid):
            from .. import planner
            boot = conn_data[0]
            nxt = squadmod.gw_context(boot["events"])[1]
            undone = None
            if body.get("clear"):
                old = squadmod.OVERRIDES.get("made")
                undone = old["transfers"] if old and old["team"] == tid and old["gw"] == nxt else []
                made = None
            else:
                if int(body["gw"]) != nxt:
                    raise ValueError(f"Only transfers for GW{nxt} can be marked as made")
                new = [{"out": int(t["out"]), "in": int(t["in"])} for t in body.get("transfers") or []]
                if not new:
                    raise ValueError("No transfers to record")
                # check position, budget and club limit against the squad including anything already recorded
                planner.simulate(squadmod.load_squad(client, tid, boot), {e["id"]: e for e in boot["elements"]},
                                 [dict(t, gw=nxt) for t in new], nxt, [])
                old = squadmod.OVERRIDES.get("made")
                old = old["transfers"] if old and old["team"] == tid and old["gw"] == nxt else []
                made = {"team": tid, "gw": nxt, "transfers": old + new}
            squadmod.OVERRIDES["made"] = made
            db.set_meta(w.conn, "made", made)
            return {**_made(conn_data, client, tid), "undone": undone}          # the page puts these back in your plan
        return w.call(go, team_id)

    @app.get("/api/state")
    def api_state(team_id: str | None = None):
        """Your transfer plan and picked lineups, so every device shows the same."""
        return w.state(w.team(team_id))

    @app.post("/api/state")
    def api_state_save(body: dict = Body(...), team_id: str | None = None):
        tid = w.team(team_id)
        plan, lineup = body.get("plan"), body.get("lineup")
        if not (isinstance(plan, dict) and isinstance(plan.get("transfers"), list) and isinstance(plan.get("chips"), list)
                and isinstance(lineup, dict) and len(json.dumps([plan, lineup])) <= 50_000):
            raise HTTPException(400, "Malformed plan or lineup")
        with w.lock:
            cur = w.state(tid)
            if body.get("rev") != cur["rev"]:                  # saved from another device since: the caller takes ours
                raise HTTPException(409, cur)
            new = {"rev": cur["rev"] + 1, "plan": {"transfers": plan["transfers"], "chips": plan["chips"]}, "lineup": lineup}
            new["checks"] = myteam.keep_checks(cur, new)       # a tick only stands while that part of the team is unchanged
            db.set_meta(w.conn, f"state:{tid}", new)
            w.note_chips(tid)
        return {"rev": new["rev"]}

    @app.post("/api/checks")
    def api_checks(body: dict = Body(...), team_id: str | None = None):
        """Tick or untick one line of the deadline checklist: {"gw", "item", "done"}."""
        def go(conn_data, client, tid):
            gw, item = squadmod.gw_context(conn_data[0]["events"])[1], body.get("item")
            if item not in myteam.ITEMS or body.get("gw") != gw:
                raise ValueError(f"Only GW{gw}'s transfers, captain, bench and chip can be ticked")
            with w.lock:
                s = w.state(tid)
                ch = myteam.checks(s, gw)
                done = [k for k in myteam.ITEMS if (k in ch["done"] or k == item) and (k != item or body.get("done"))]
                s["checks"] = {**ch, "done": done}
                db.set_meta(w.conn, f"state:{tid}", s)
            return s["checks"]
        return w.call(go, team_id)

    @app.post("/api/myteam/read")
    def api_myteam_read(body: dict = Body(...), team_id: str | None = None):
        """Names typed or pasted from FPL -> players. Saves nothing."""
        def go(conn_data, client, tid):
            boot = conn_data[0]
            sq = squadmod.load_squad(client, tid, boot)
            mine = myteam.fielded(sq, w.state(tid), {e["id"]: e for e in boot["elements"]}) | {k.element for k in sq.picks}
            return {**myteam.parse(str(body.get("text") or ""), boot, mine), "gw": sq.next_gw}
        return w.call(go, team_id)

    @app.post("/api/myteam")
    def api_myteam(body: dict = Body(...), team_id: str | None = None):
        """Record the team you set on FPL: {"ids": fifteen in order, "c", "v", "chip", "drop_later"}."""
        def go(conn_data, client, tid):
            boot = conn_data[0]
            with w.lock:
                cur = w.state(tid)
                try:
                    new = myteam.build(squadmod.load_squad(client, tid, boot), boot, cur, [int(i) for i in body.get("ids") or []],
                                       int(body.get("c") or 0), int(body.get("v") or 0), body.get("chip") or None, bool(body.get("drop_later")))
                except myteam.LaterPlans as e:
                    raise HTTPException(409, str(e))
                new["rev"] = cur["rev"] + 1
                db.set_meta(w.conn, f"state:{tid}", new)
                w.note_chips(tid)
            return new
        return w.call(go, team_id)

    @app.get("/api/alerts")
    def api_alerts():
        s = db.get_meta(w.conn, alerts.KEY)
        return {"on": bool(s), "url": s["url"] if s else None}

    @app.post("/api/alerts")
    def api_alerts_set(body: dict = Body(...)):
        """{"on": true, "url": optional ntfy channel}, {"on": false} or {"test": true}."""
        if body.get("test"):
            s = db.get_meta(w.conn, alerts.KEY)
            if not s:
                raise HTTPException(400, "Alerts are off")
            try:
                alerts.send(s["url"], "FPL Dugout", "Test alert: your phone is connected.")
            except requests.RequestException:
                raise HTTPException(502, "Could not reach the alert service. Try again in a minute.")
        elif body.get("on"):
            try:
                alerts.enable(w.conn, body.get("url"))
            except ValueError as e:
                raise HTTPException(400, str(e))
        else:
            db.set_meta(w.conn, alerts.KEY, None)
        return api_alerts()

    @app.get("/api/transfers")
    def api_transfers(team_id: str | None = None):
        return w.call(transfersmod.build, team_id)

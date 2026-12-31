"""What every route needs: the database, the FPL client, your saved plan, and turning problems into clear answers."""
from __future__ import annotations

import json
import logging
import shutil
import subprocess
import sys
import threading
import time

from fastapi import HTTPException

from . import config, db, decide, home, imgcache, media, outlook, players, recommend, service, squad as squadmod, strategy, workflow
from .client import FPLError

log = logging.getLogger(__name__)
server_log = logging.getLogger("uvicorn.error")    # reaches the service journal; the fpl loggers' info lines do not
INGEST_POLL = 60    # seconds between checks for a finished ingest


class Web:
    def __init__(self, conn, client, templates, real: bool = False):
        self.conn, self.client, self.templates, self.real = conn, client, templates, real
        self.lock = threading.Lock()                  # one change to the saved plan at a time
        self.simulated: dict = {}                     # simulated futures, by what they depend on
        self.simulate = None                          # set by routes/advice.py
        self._rebuilding = threading.Lock()

    # ---------- whose team, and what is saved for it ----------
    @staticmethod
    def tid(team_id) -> int | None:
        if not team_id:
            return None
        try:
            return int(team_id)
        except (TypeError, ValueError):
            raise HTTPException(400, "team_id must be a number") from None

    def team(self, team_id) -> int:
        tid = self.tid(team_id or config.TEAM_ID)
        if not tid:
            raise HTTPException(400, "Set FPL_TEAM_ID or pass ?team_id=")
        return tid

    def state(self, tid: int) -> dict:
        return db.get_meta(self.conn, f"state:{tid}") or {"rev": 0, "plan": {"transfers": [], "chips": []}, "lineup": {}}

    def note_chips(self, tid: int) -> None:
        """Remember the chip weeks and transfers saved in your plan, so Home and the transfer call allow for them too."""
        if str(config.TEAM_ID or "").isdigit() and tid != int(config.TEAM_ID):
            return                                              # looking at someone else's team must not change your own
        plan = self.state(tid).get("plan") or {}
        weeks = {c["chip"]: int(c["gw"]) for c in plan.get("chips", [])
                 if isinstance(c, dict) and isinstance(c.get("chip"), str) and str(c.get("gw", "")).isdigit()}
        moves = [t for t in plan.get("transfers", [])
                 if isinstance(t, dict) and all(str(t.get(k, "")).isdigit() for k in ("gw", "out", "in"))]
        squadmod.OVERRIDES["planned"] = {"team": tid, "chips": weeks, "transfers": moves} if weeks or moves else None

    # ---------- answering ----------
    def call(self, fn, team_id, *args, **kw):
        """fn(ingested data, FPL client, team id, ...), with problems as clear messages."""
        tid = self.team(team_id)
        try:
            return fn(service.load_ingested(self.conn), self.client, tid, *args, **kw)
        except service.NoDataError as e:
            raise HTTPException(503, str(e))
        except (ValueError, KeyError, TypeError) as e:   # includes planner.PlanError
            if not isinstance(e, ValueError) or isinstance(e, json.JSONDecodeError):
                log.exception("unexpected %s", type(e).__name__)      # a bug, not a bad request: keep the evidence
            raise HTTPException(400, str(e))
        except FPLError as e:
            raise HTTPException(502, f"FPL API problem: {e}")

    # ---------- keeping answers ready ----------
    def prewarm(self) -> None:
        """Work out what the first visit asks for, so it is quick."""
        if not config.TEAM_ID:
            return
        try:
            tid, data = int(config.TEAM_ID), service.load_ingested(self.conn)
            d = home.build(data, self.client, tid, last_ingest=db.get_meta(self.conn, "last_ingest"), light=True)
            nxt = d["next_gw"]
            try:
                workflow.plan(data, self.client, tid, nxt, [], [])                       # the score on Transfers
            except Exception:
                log.info("score prewarm skipped", exc_info=True)
            try:                                                                       # transfer options and their odds
                strategy.build(data, self.client, tid, nxt, [], [], 5, risk="balanced")
                mine = self.state(tid)["plan"]                                          # what Home and Transfers ask for
                strategy.build(data, self.client, tid, nxt, mine.get("transfers"), mine.get("chips"), 5, risk="balanced")
                self.simulate(nxt, 5, config.TEAM_ID, "balanced", 6)
                decide.chip_plan(data, self.client, tid, nxt)
            except Exception:
                log.info("strategy prewarm skipped", exc_info=True)
            m = json.loads(media.meta_json(self.conn))
            for p in d.get("lineup", []):                                               # your squad's photos and every badge
                imgcache.get("p", (m["p"].get(str(p["id"])) or [""])[0])
            for code in set(m["t"].values()):
                imgcache.get("b", str(code))
        except Exception:
            log.info("prewarm skipped", exc_info=True)

    def rebuild(self) -> None:
        """New projections from the latest data, then everything worked out from them."""
        with self._rebuilding:
            if not (self.real and self._project_aside() and recommend.adopt()):
                recommend.reset_projections()              # work them out here instead, on the next request
            strategy.clear_cache()
            for cache in (home._CACHE, self.simulated, outlook._CACHE, players._CACHE):
                cache.clear()
            self.prewarm()

    @staticmethod
    def _project_aside() -> bool:
        """Do the long calculation in a process of its own, so pages stay quick and show the old figures until it is done."""
        nice = [shutil.which("nice"), "-n", "10"] if shutil.which("nice") else []
        try:
            subprocess.run([*nice, sys.executable, "-m", "fpl.recommend"], cwd=config.ROOT, check=True, capture_output=True, timeout=600)
            return True
        except (OSError, subprocess.SubprocessError) as e:
            log.warning("projections could not be worked out aside: %s %s", e, (getattr(e, "stderr", None) or b"")[-500:])
            return False

    def warm_up(self) -> None:
        with self._rebuilding:                             # not at the same time as a rebuild
            self.prewarm()

    def check_ingest(self) -> bool:
        """Rebuild if an ingest has asked for it since the last automatic rebuild (ingest.request_projections)."""
        stamp = db.get_meta(self.conn, "proj_stamp")
        if not stamp or stamp == db.get_meta(self.conn, "proj_seen"):
            return False
        start = time.monotonic()
        self.rebuild()
        server_log.info("projection rebuild finished in %.1fs (requested %s)", time.monotonic() - start, stamp)
        db.set_meta(self.conn, "proj_seen", stamp)
        return True

    def watch_ingest(self) -> None:
        while True:
            try:
                self.check_ingest()
            except Exception:
                log.warning("automatic projection refresh failed", exc_info=True)
            time.sleep(INGEST_POLL)

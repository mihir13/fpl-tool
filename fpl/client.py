"""Polite FPL API client: on-disk cache, minimum request spacing, retries, stale fallback."""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import logging
import time
from pathlib import Path

import requests

from . import config

log = logging.getLogger(__name__)

TTL = {  # seconds
    "bootstrap-static": 3600,
    "fixtures": 3600,
    "element-summary": 6 * 3600,
    "entry": 600,
    "event": 120,         # live points
    "event-status": 120,
}


PAUSE = 60            # seconds an impatient client leaves a part of FPL alone after it fails
FOREVER = 10 * 365 * 86400
_IMMUTABLE = re.compile(r"^(?:event/(\d+)/live/|entry/\d+/event/(\d+)/picks/)$")   # fixed once their GW is final


class FPLError(RuntimeError):
    pass


class FPLClient:
    def __init__(self, base_url=None, cache_dir=None, min_interval=None,
                 session=None, sleep=time.sleep, clock=time.time, retries=3, impatient=False):
        """impatient: somebody is waiting for the page. FPL closes its team pages for a while after every deadline, so a saved copy
        gets one quick try, and after a failure that part of FPL is left alone for a minute. Data jobs keep all their retries."""
        self.base_url = (base_url or config.BASE_URL).rstrip("/") + "/"
        self.cache_dir = Path(cache_dir or config.CACHE_DIR)
        self.min_interval = config.MIN_INTERVAL if min_interval is None else min_interval
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": config.USER_AGENT})
        self._sleep, self._clock, self.retries = sleep, clock, retries
        self._last_request = 0.0
        self._lock = threading.Lock()      # one outbound request at a time: spacing + no duplicate fetches
        self.live_requests = 0
        self.impatient = impatient
        self._down: dict[str, float] = {}   # part of the API ("entry", "event", ...) -> when it last failed

    # -- cache ---------------------------------------------------------
    def _cache_path(self, path: str) -> Path:
        slug = path.strip("/").replace("/", "__") or "root"
        digest = hashlib.sha1(path.encode()).hexdigest()[:8]
        return self.cache_dir / f"{slug}.{digest}.json"

    def _read_cache(self, path: str):
        f = self._cache_path(path)
        if not f.exists():
            return None
        try:
            blob = json.loads(f.read_text())
            return blob["fetched_at"], blob["data"]
        except (ValueError, KeyError):
            return None

    def _write_cache(self, path: str, data) -> None:
        f = self._cache_path(path)
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")   # unique: requests run in threads
        tmp.write_text(json.dumps({"fetched_at": self._clock(), "data": data}))
        tmp.replace(f)

    def _finished_gws(self) -> set:
        """GWs that are finished and checked, read from the cached bootstrap (never hits the network)."""
        now = self._clock()
        memo = getattr(self, "_fin", None)
        if memo and now - memo[0] < 60:
            return memo[1]
        c = self._read_cache("bootstrap-static/")
        done = {e["id"] for e in (c[1].get("events", []) if c else []) if e.get("finished") and e.get("data_checked")}
        self._fin = (now, done)
        return done

    def _default_ttl(self, path: str) -> float:
        m = _IMMUTABLE.match(path)
        if m:
            gw = int(m.group(1) or m.group(2))
            if gw in self._finished_gws():
                return FOREVER      # a finished gameweek never changes: fetch once, then serve from disk
        return TTL.get(path.split("/")[0], 600)

    # -- http ----------------------------------------------------------
    def _paused(self, path: str) -> bool:
        return self.impatient and self._clock() - self._down.get(path.split("/")[0], -PAUSE) < PAUSE

    def get(self, path: str, ttl: float | None = None, force: bool = False):
        path = path.lstrip("/")
        if ttl is None:
            ttl = self._default_ttl(path)
        cached = self._read_cache(path)
        if cached and not force and self._clock() - cached[0] < ttl:
            return cached[1]
        if cached and not force and self._paused(path):
            return cached[1]                          # not even queueing behind somebody else's request
        with self._lock:
            cached2 = self._read_cache(path)          # another thread may have just fetched it
            if cached2 and not force and self._clock() - cached2[0] < ttl:
                return cached2[1]
            if not force and self._paused(path):      # it failed while we queued
                if cached2:
                    return cached2[1]
                raise FPLError(f"{path}: FPL is not answering (it closes for a while after each deadline); try again in a minute")
            try:
                data = self._fetch(path, quick=self.impatient and bool(cached) and not force)
            except FPLError:
                if cached:
                    log.warning("FPL API unavailable for %s, serving stale cache", path)
                    return cached[1]
                raise
            self._write_cache(path, data)
            return data

    def _fetch(self, path: str, quick: bool = False):
        last_err = None
        for attempt in range(1 if quick else self.retries):
            wait = self.min_interval - (self._clock() - self._last_request)
            if wait > 0:
                self._sleep(wait)
            self._last_request = self._clock()
            self.live_requests += 1
            try:
                r = self.session.get(self.base_url + path, timeout=8 if quick else 30)
            except requests.RequestException as e:
                last_err = e
            else:
                if r.status_code == 200:
                    try:
                        return r.json()
                    except ValueError as e:  # FPL serves HTML during updates
                        last_err = e
                elif r.status_code in (403, 404):
                    raise FPLError(f"{path}: HTTP {r.status_code}")
                else:
                    last_err = FPLError(f"{path}: HTTP {r.status_code}")
            if not quick:
                self._sleep(2 ** attempt * 2)
        self._down[path.split("/")[0]] = self._clock()
        raise FPLError(f"{path}: failed after {attempt + 1} attempts: {last_err}")

    # -- endpoints -----------------------------------------------------
    def bootstrap(self, **kw): return self.get("bootstrap-static/", **kw)
    def fixtures(self, **kw): return self.get("fixtures/", **kw)
    def element_summary(self, pid, **kw): return self.get(f"element-summary/{pid}/", **kw)
    def live(self, gw, **kw): return self.get(f"event/{gw}/live/", **kw)
    def event_status(self, **kw): return self.get("event-status/", **kw)
    def entry(self, team_id, **kw): return self.get(f"entry/{team_id}/", **kw)
    def history(self, team_id, **kw): return self.get(f"entry/{team_id}/history/", **kw)
    def picks(self, team_id, gw, **kw): return self.get(f"entry/{team_id}/event/{gw}/picks/", **kw)
    def transfers(self, team_id, **kw): return self.get(f"entry/{team_id}/transfers/", **kw)

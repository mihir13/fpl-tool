"""Polite FPL API client: on-disk cache, minimum request spacing, retries, stale fallback."""
from __future__ import annotations

import hashlib
import json
import os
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


class FPLError(RuntimeError):
    pass


class FPLClient:
    def __init__(self, base_url=None, cache_dir=None, min_interval=None,
                 session=None, sleep=time.sleep, clock=time.time, retries=3):
        self.base_url = (base_url or config.BASE_URL).rstrip("/") + "/"
        self.cache_dir = Path(cache_dir or config.CACHE_DIR)
        self.min_interval = config.MIN_INTERVAL if min_interval is None else min_interval
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": config.USER_AGENT})
        self._sleep, self._clock, self.retries = sleep, clock, retries
        self._last_request = 0.0
        self._lock = threading.Lock()      # one outbound request at a time: spacing + no duplicate fetches
        self.live_requests = 0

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

    # -- http ----------------------------------------------------------
    def get(self, path: str, ttl: float | None = None, force: bool = False):
        path = path.lstrip("/")
        if ttl is None:
            ttl = TTL.get(path.split("/")[0], 600)
        cached = self._read_cache(path)
        if cached and not force and self._clock() - cached[0] < ttl:
            return cached[1]
        with self._lock:
            cached2 = self._read_cache(path)          # another thread may have just fetched it
            if cached2 and not force and self._clock() - cached2[0] < ttl:
                return cached2[1]
            try:
                data = self._fetch(path)
            except FPLError:
                if cached:
                    log.warning("FPL API unavailable for %s, serving stale cache", path)
                    return cached[1]
                raise
            self._write_cache(path, data)
            return data

    def _fetch(self, path: str):
        last_err = None
        for attempt in range(self.retries):
            wait = self.min_interval - (self._clock() - self._last_request)
            if wait > 0:
                self._sleep(wait)
            self._last_request = self._clock()
            self.live_requests += 1
            try:
                r = self.session.get(self.base_url + path, timeout=30)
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
            self._sleep(2 ** attempt * 2)
        raise FPLError(f"{path}: failed after {self.retries} attempts: {last_err}")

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

"""SQLite storage: dated JSON snapshots of API responses (history for later modelling)."""
import json
import sqlite3
import threading
from datetime import datetime, timezone

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
  name TEXT NOT NULL, key TEXT NOT NULL DEFAULT '', day TEXT NOT NULL,
  fetched_at TEXT NOT NULL, body TEXT NOT NULL,
  PRIMARY KEY (name, key, day));
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS price_changes (
  element INTEGER NOT NULL, ts TEXT NOT NULL, old INTEGER NOT NULL, new INTEGER NOT NULL,
  PRIMARY KEY (element, ts));
CREATE TABLE IF NOT EXISTS news_log (
  element INTEGER NOT NULL, ts TEXT NOT NULL, status TEXT, chance INTEGER, news TEXT,
  old_status TEXT, old_chance INTEGER,
  PRIMARY KEY (element, ts));
"""


class _Rows:
    """Fully fetched result: safe to read after the lock is released."""
    def __init__(self, rows, rowcount=-1):
        self._rows, self.rowcount = rows, rowcount

    def fetchone(self):
        return self._rows.pop(0) if self._rows else None

    def fetchall(self):
        rows, self._rows = self._rows, []
        return rows

    def __iter__(self):
        return iter(self.fetchall())


class SafeConn:
    """One sqlite connection shared by the web server's worker threads.

    A bare sqlite3 connection must not be used from several threads at once (cursors interleave and return
    wrong/empty rows, "API misuse", half-read JSON). Every call here holds one lock and fully fetches its result
    before releasing it. File databases use WAL + a busy timeout so the cron ingest can write while pages read.
    """
    def __init__(self, path):
        self._lock = threading.RLock()
        self._c = sqlite3.connect(str(path), check_same_thread=False, timeout=30)
        if str(path) != ":memory:":
            self._c.execute("PRAGMA journal_mode=WAL")
            self._c.execute("PRAGMA synchronous=NORMAL")
        self._c.execute("PRAGMA busy_timeout=30000")
        self._c.executescript(SCHEMA)

    def execute(self, sql, params=()):
        with self._lock:
            cur = self._c.execute(sql, params)
            return _Rows(cur.fetchall() if cur.description else [], cur.rowcount)

    def executemany(self, sql, seq):
        with self._lock:
            return _Rows([], self._c.executemany(sql, seq).rowcount)

    def executescript(self, sql):
        with self._lock:
            self._c.executescript(sql)

    def commit(self):
        with self._lock:
            self._c.commit()

    def close(self):
        with self._lock:
            self._c.close()


def connect(path=None) -> SafeConn:
    path = path or config.DB_PATH
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    return SafeConn(path)


def _now():
    return datetime.now(timezone.utc)


def put_snapshot(conn, name, data, key=""):
    now = _now()
    conn.execute("INSERT OR REPLACE INTO snapshots VALUES (?,?,?,?,?)",
                 (name, str(key), now.date().isoformat(), now.isoformat(), json.dumps(data)))
    conn.commit()


_PARSED: dict = {}     # (name, key) -> (day, fetched_at, parsed); big snapshots are parsed once per refresh, not per request


def latest_snapshot(conn, name, key=""):
    k = (id(conn), name, str(key))
    head = conn.execute("SELECT day, fetched_at FROM snapshots WHERE name=? AND key=? "
                        "ORDER BY day DESC LIMIT 1", k[1:]).fetchone()
    if not head:
        return None
    hit = _PARSED.get(k)
    if hit and hit[0] == tuple(head):
        return hit[1]
    row = conn.execute("SELECT body FROM snapshots WHERE name=? AND key=? AND day=? ", (*k[1:], head[0])).fetchone()
    data = json.loads(row[0]) if row else None
    _PARSED[k] = (tuple(head), data)
    return data


def snapshot_before(conn, name, when: str, key=""):
    """The last snapshot saved before `when` (ISO time), or None: what was known at that moment."""
    row = conn.execute("SELECT body FROM snapshots WHERE name=? AND key=? AND fetched_at<? ORDER BY fetched_at DESC LIMIT 1",
                       (name, str(key), when.replace("Z", ""))).fetchone()
    return json.loads(row[0]) if row else None


_ALL: dict = {}


def all_latest(conn, name):
    """{key: data} using each key's most recent snapshot. Parsed once per refresh, not once per request."""
    sig = conn.execute("SELECT COUNT(*), MAX(fetched_at) FROM snapshots WHERE name=?", (name,)).fetchone()
    k = (id(conn), name)
    hit = _ALL.get(k)
    if hit and hit[0] == tuple(sig):
        return hit[1]
    rows = conn.execute("SELECT key, body FROM snapshots s WHERE name=? AND day="
                        "(SELECT MAX(day) FROM snapshots WHERE name=s.name AND key=s.key)",
                        (name,)).fetchall()
    data = {k2: json.loads(b) for k2, b in rows}
    _ALL[k] = (tuple(sig), data)
    return data


def set_meta(conn, k, v):
    conn.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (k, json.dumps(v)))
    conn.commit()


def get_meta(conn, k, default=None):
    row = conn.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    return json.loads(row[0]) if row else default

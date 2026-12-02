"""SQLite storage: dated JSON snapshots of API responses (history for later modelling)."""
import json
import sqlite3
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


def connect(path=None) -> sqlite3.Connection:
    path = path or config.DB_PATH
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.executescript(SCHEMA)
    return conn


def _now():
    return datetime.now(timezone.utc)


def put_snapshot(conn, name, data, key=""):
    now = _now()
    conn.execute("INSERT OR REPLACE INTO snapshots VALUES (?,?,?,?,?)",
                 (name, str(key), now.date().isoformat(), now.isoformat(), json.dumps(data)))
    conn.commit()


def latest_snapshot(conn, name, key=""):
    row = conn.execute("SELECT body FROM snapshots WHERE name=? AND key=? "
                       "ORDER BY day DESC LIMIT 1", (name, str(key))).fetchone()
    return json.loads(row[0]) if row else None


def all_latest(conn, name):
    """{key: data} using each key's most recent snapshot."""
    rows = conn.execute("SELECT key, body FROM snapshots s WHERE name=? AND day="
                        "(SELECT MAX(day) FROM snapshots WHERE name=s.name AND key=s.key)",
                        (name,)).fetchall()
    return {k: json.loads(b) for k, b in rows}


def set_meta(conn, k, v):
    conn.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (k, json.dumps(v)))
    conn.commit()


def get_meta(conn, k, default=None):
    row = conn.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    return json.loads(row[0]) if row else default

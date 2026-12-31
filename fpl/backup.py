"""A small nightly copy of what cannot be downloaded again: your saved plans and settings, the price and injury logs, each day's
player list (what was known before a deadline) and the forecasts. Match histories are left out: the next ingest fetches them.

    python -m fpl.backup --to /var/backups/fpl-tool     # make a copy, check it opens, keep the newest KEEP
    python -m fpl.backup --restore FILE                 # put a copy back; adds and replaces rows, never deletes any

The files hold your team id, so they are readable by their owner only.
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import tarfile
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config, db

KEEP = 14                                             # copies
FRESH_DAYS = 7                                        # match histories and fixtures kept per day; only the newest is ever read
TABLES = ("meta", "price_changes", "news_log")
FOLDERS = ("study", "rivals", "livefpl")


def _copy(src: sqlite3.Connection, dst: sqlite3.Connection) -> None:
    for t in TABLES:
        rows = src.execute(f"SELECT * FROM {t}").fetchall()
        if rows:
            dst.executemany(f"INSERT OR REPLACE INTO {t} VALUES ({','.join('?' * len(rows[0]))})", rows)
    for row in src.execute("SELECT * FROM snapshots WHERE name='bootstrap'"):     # one at a time: each is megabytes
        dst.execute("INSERT OR REPLACE INTO snapshots VALUES (?,?,?,?,?)", row)
    dst.commit()


def make(folder: Path, now: datetime | None = None, keep: int = KEEP) -> Path:
    """Write fpl-YYYY-MM-DD.tar.gz in `folder` and drop the oldest beyond `keep`. Raises if the copy does not open cleanly."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"fpl-{(now or datetime.now(timezone.utc)).date().isoformat()}.tar.gz"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        small = Path(tmp) / "fpl.db"
        src, dst = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True, timeout=30), sqlite3.connect(small)
        dst.executescript(db.SCHEMA)
        _copy(src, dst)
        want, got = (c.execute("SELECT COUNT(*) FROM meta").fetchone()[0] for c in (src, dst))
        ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
        src.close(); dst.close()
        if ok != "ok" or got < want:
            raise RuntimeError(f"backup check failed: {ok}, {got} of {want} settings")
        packed = Path(tmp) / "copy.tar.gz"
        with tarfile.open(packed, "w:gz", compresslevel=6) as tar:
            tar.add(small, "fpl.db")
            for f in FOLDERS:
                if (config.DATA_DIR / f).is_dir():
                    tar.add(config.DATA_DIR / f, f)
        os.chmod(packed, 0o600)
        packed.replace(out)
    for old in sorted(folder.glob("fpl-????-??-??.tar.gz"))[:-keep]:
        old.unlink()
    return out


def restore(file: Path) -> None:
    """Put a copy back into the data folder. Run the ingest afterwards for match histories and fixtures."""
    with tempfile.TemporaryDirectory() as tmp, tarfile.open(file) as tar:
        tar.extractall(tmp, filter="data")
        config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        src, dst = sqlite3.connect(Path(tmp) / "fpl.db"), sqlite3.connect(config.DB_PATH, timeout=30)
        dst.executescript(db.SCHEMA)
        _copy(src, dst)
        src.close(); dst.close()
        for f in FOLDERS:
            for p in (Path(tmp) / f).rglob("*"):
                if p.is_file():
                    to = config.DATA_DIR / p.relative_to(tmp)
                    to.parent.mkdir(parents=True, exist_ok=True)
                    to.write_bytes(p.read_bytes())


def tidy(conn, now: datetime | None = None, days: int = FRESH_DAYS) -> int:
    """Stop the database growing by megabytes a day: drop match histories and fixture lists older than `days` that a newer copy
    replaces. Each new copy contains everything the old one did. Player lists are kept: they record what was known each day."""
    before = ((now or datetime.now(timezone.utc)) - timedelta(days=days)).date().isoformat()
    n = conn.execute("DELETE FROM snapshots WHERE name IN ('element_summary','fixtures') AND day<? AND EXISTS "
                     "(SELECT 1 FROM snapshots n WHERE n.name=snapshots.name AND n.key=snapshots.key AND n.day>snapshots.day)", (before,)).rowcount
    conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")      # a large delete otherwise leaves an equally large working file behind
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--to", type=Path, default=config.DATA_DIR / "backups")
    ap.add_argument("--restore", type=Path)
    a = ap.parse_args()
    if a.restore:
        restore(a.restore)
        return print("restored", a.restore.name)
    out = make(a.to)
    print(f"{datetime.now(timezone.utc):%F %H:%M} {out.name} {out.stat().st_size / 1e6:.1f} MB, tidied {tidy(db.connect())} old copies")


if __name__ == "__main__":
    main()

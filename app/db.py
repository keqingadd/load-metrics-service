"""SQLite 访问层：只用标准库 sqlite3，不引 ORM。"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
    ts_utc   TEXT PRIMARY KEY,
    ts_local TEXT NOT NULL,
    load_mw  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_readings_local ON readings(ts_local);

CREATE TABLE IF NOT EXISTS daily_metrics (
    day         TEXT PRIMARY KEY,
    avg_mw      REAL NOT NULL,
    peak_mw     REAL NOT NULL,
    min_mw      REAL NOT NULL,
    energy_mwh  REAL NOT NULL,
    peak_ts_utc TEXT NOT NULL,
    n_hours     INTEGER NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS etl_runs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    rows_total INTEGER DEFAULT 0,
    rows_new   INTEGER DEFAULT 0,
    status     TEXT NOT NULL,
    message    TEXT
);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


@contextmanager
def session(db_path: str | Path):
    conn = connect(db_path)
    try:
        yield conn
    finally:
        conn.close()

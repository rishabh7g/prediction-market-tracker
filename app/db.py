"""SQLite persistence layer with normalized prediction-market schema."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS markets (
    event_ticker TEXT PRIMARY KEY,
    series_ticker TEXT NOT NULL,
    title TEXT NOT NULL,
    topic TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'kalshi',
    market_type TEXT NOT NULL,
    status TEXT NOT NULL,
    close_time TEXT,
    result_value REAL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date_str TEXT NOT NULL,
    ts INTEGER NOT NULL,
    source TEXT NOT NULL DEFAULT 'kalshi',
    topic TEXT NOT NULL,
    event_ticker TEXT NOT NULL,
    implied_value REAL,
    actual_value REAL,
    volume REAL NOT NULL DEFAULT 0.0,
    avg_spread REAL NOT NULL DEFAULT 0.0,
    low_liquidity INTEGER NOT NULL DEFAULT 0,
    raw_prob_sum REAL NOT NULL DEFAULT 0.0,
    UNIQUE(event_ticker, date_str, source),
    FOREIGN KEY(event_ticker) REFERENCES markets(event_ticker)
);

CREATE TABLE IF NOT EXISTS collector_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ran_at TEXT NOT NULL,
    status TEXT NOT NULL,
    events_synced INTEGER NOT NULL DEFAULT 0,
    snapshots_written INTEGER NOT NULL DEFAULT 0,
    message TEXT
);

CREATE INDEX IF NOT EXISTS idx_snapshots_event_date
    ON snapshots(event_ticker, date_str);
"""


class Database:
    """Lightweight SQLite wrapper for the prediction market tracker."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)

    def get_or_set_start_date(self, default_date: str) -> str:
        """Persist the tracker's initial start date so daily runs only collect from day 1 onward."""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT value FROM metadata WHERE key = 'start_date_utc'"
            ).fetchone()
            if row:
                return str(row["value"])
            conn.execute(
                "INSERT INTO metadata (key, value) VALUES ('start_date_utc', ?)",
                (default_date,),
            )
            return default_date

    def upsert_market(self, market: dict[str, Any]) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO markets (
                    event_ticker, series_ticker, title, topic, source,
                    market_type, status, close_time, result_value, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_ticker) DO UPDATE SET
                    title = excluded.title,
                    status = excluded.status,
                    close_time = excluded.close_time,
                    result_value = COALESCE(excluded.result_value, markets.result_value),
                    updated_at = excluded.updated_at
                """,
                (
                    market["event_ticker"],
                    market["series_ticker"],
                    market["title"],
                    market["topic"],
                    market.get("source", "kalshi"),
                    market["market_type"],
                    market["status"],
                    market.get("close_time"),
                    market.get("result_value"),
                    now_iso,
                ),
            )

    def upsert_snapshot(self, snap: dict[str, Any]) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO snapshots (
                    date_str, ts, source, topic, event_ticker,
                    implied_value, actual_value, volume, avg_spread,
                    low_liquidity, raw_prob_sum
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_ticker, date_str, source) DO UPDATE SET
                    ts = excluded.ts,
                    implied_value = COALESCE(excluded.implied_value, snapshots.implied_value),
                    actual_value = COALESCE(excluded.actual_value, snapshots.actual_value),
                    volume = excluded.volume,
                    avg_spread = excluded.avg_spread,
                    low_liquidity = excluded.low_liquidity,
                    raw_prob_sum = excluded.raw_prob_sum
                """,
                (
                    snap["date_str"],
                    snap["ts"],
                    snap.get("source", "kalshi"),
                    snap["topic"],
                    snap["event_ticker"],
                    snap.get("implied_value"),
                    snap.get("actual_value"),
                    snap.get("volume", 0.0),
                    snap.get("avg_spread", 0.0),
                    1 if snap.get("low_liquidity") else 0,
                    snap.get("raw_prob_sum", 0.0),
                ),
            )

    def record_collector_run(
        self,
        status: str,
        events_synced: int,
        snapshots_written: int,
        message: str = "",
    ) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO collector_runs (ran_at, status, events_synced, snapshots_written, message)
                VALUES (?, ?, ?, ?, ?)
                """,
                (now_iso, status, events_synced, snapshots_written, message),
            )

    def list_markets(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM markets ORDER BY updated_at DESC, event_ticker ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    def get_market(self, event_ticker: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM markets WHERE event_ticker = ?", (event_ticker,)
            ).fetchone()
            return dict(row) if row else None

    def get_snapshots(self, event_ticker: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM snapshots
                WHERE event_ticker = ?
                ORDER BY date_str ASC
                """,
                (event_ticker,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_latest_run(self) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM collector_runs ORDER BY id DESC LIMIT 1"
            ).fetchone()
            return dict(row) if row else None


from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


DB_PATH = Path("storage/kitt.db")


def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def initialise_feed_monitor():
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS kitt_feed_status (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider TEXT NOT NULL,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                status TEXT NOT NULL,
                received_count INTEGER NOT NULL DEFAULT 0,
                latest_timestamp TEXT,
                checked_at TEXT NOT NULL,
                duration_ms INTEGER,
                message TEXT,
                details_json TEXT
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_kitt_feed_latest
            ON kitt_feed_status(symbol, timeframe, checked_at)
        """)


def record_feed_result(
    provider: str,
    symbol: str,
    timeframe: str,
    status: str,
    received_count: int = 0,
    latest_timestamp: str | None = None,
    duration_ms: int | None = None,
    message: str | None = None,
    details: dict | None = None,
):
    initialise_feed_monitor()
    now = datetime.now(timezone.utc).isoformat()

    with _connect() as conn:
        cursor = conn.execute("""
            INSERT INTO kitt_feed_status (
                provider, symbol, timeframe, status,
                received_count, latest_timestamp, checked_at,
                duration_ms, message, details_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            provider,
            symbol.upper(),
            timeframe.upper(),
            status,
            max(0, int(received_count)),
            latest_timestamp,
            now,
            duration_ms,
            message,
            json.dumps(details or {}, sort_keys=True),
        ))

        return cursor.lastrowid


def get_latest_feed_status(
    symbol: str | None = None,
    timeframe: str | None = None,
):
    initialise_feed_monitor()

    conditions = []
    params = []

    if symbol:
        conditions.append("symbol = ?")
        params.append(symbol.upper())

    if timeframe:
        conditions.append("timeframe = ?")
        params.append(timeframe.upper())

    where = "WHERE " + " AND ".join(conditions) if conditions else ""

    with _connect() as conn:
        rows = conn.execute(f"""
            SELECT * FROM kitt_feed_status
            {where}
            AND id IN (
                SELECT MAX(id) FROM kitt_feed_status
                GROUP BY provider, symbol, timeframe
            )
            ORDER BY checked_at DESC
            LIMIT 100
        """ if where else """
            SELECT * FROM kitt_feed_status
            WHERE id IN (
                SELECT MAX(id) FROM kitt_feed_status
                GROUP BY provider, symbol, timeframe
            )
            ORDER BY checked_at DESC
            LIMIT 100
        """, params).fetchall()

    results = []
    for row in rows:
        item = dict(row)
        item["details"] = json.loads(item.pop("details_json") or "{}")
        results.append(item)

    return results


def get_feed_summary():
    records = get_latest_feed_status()

    healthy = sum(1 for row in records if row["status"] == "healthy")
    failed = sum(1 for row in records if row["status"] == "failed")
    warnings = sum(1 for row in records if row["status"] == "warning")

    return {
        "tracked_feeds": len(records),
        "healthy": healthy,
        "warning": warnings,
        "failed": failed,
        "feeds": records,
    }

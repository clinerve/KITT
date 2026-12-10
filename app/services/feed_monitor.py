
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "storage" / "kitt.db"

VALID_STATUSES = {"healthy", "warning", "failed"}


def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(
        str(DB_PATH),
        timeout=20,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=20000")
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
            CREATE INDEX IF NOT EXISTS
            idx_kitt_feed_latest
            ON kitt_feed_status(
                provider,
                symbol,
                timeframe,
                id
            )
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
    details: dict[str, Any] | None = None,
):
    if not provider or not symbol or not timeframe:
        raise ValueError(
            "Provider, symbol and timeframe are required."
        )

    status = status.lower()

    if status not in VALID_STATUSES:
        raise ValueError("Invalid feed status.")

    received_count = max(0, int(received_count))

    if duration_ms is not None:
        duration_ms = max(0, int(duration_ms))

    initialise_feed_monitor()

    now = datetime.now(timezone.utc).isoformat()

    with _connect() as conn:
        cursor = conn.execute("""
            INSERT INTO kitt_feed_status (
                provider,
                symbol,
                timeframe,
                status,
                received_count,
                latest_timestamp,
                checked_at,
                duration_ms,
                message,
                details_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            provider.strip()[:100],
            symbol.upper(),
            timeframe.upper(),
            status,
            received_count,
            latest_timestamp,
            now,
            duration_ms,
            message[:500] if message else None,
            json.dumps(
                details or {},
                sort_keys=True,
                default=str,
            ),
        ))

        return cursor.lastrowid


def get_latest_feed_status(
    symbol: str | None = None,
    timeframe: str | None = None,
    provider: str | None = None,
    source: str | None = None,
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

    if provider:
        conditions.append("provider = ?")
        params.append(provider.strip()[:100])

    if source:
        escaped_source = source.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        conditions.append("details_json LIKE ? ESCAPE '\\\\'")
        params.append(f'%"source": "{escaped_source}"%')

    where = (
        "WHERE " + " AND ".join(conditions)
        if conditions else ""
    )

    query = f"""
        SELECT *
        FROM kitt_feed_status
        {where}
        {"AND" if where else "WHERE"}
        id IN (
            SELECT MAX(id)
            FROM kitt_feed_status
            GROUP BY provider, symbol, timeframe
        )
        ORDER BY checked_at DESC
        LIMIT 100
    """

    with _connect() as conn:
        rows = conn.execute(
            query,
            params,
        ).fetchall()

    results = []

    for row in rows:
        item = dict(row)

        try:
            item["details"] = json.loads(
                item.pop("details_json") or "{}"
            )
        except (json.JSONDecodeError, TypeError):
            item["details"] = {}

        results.append(item)

    return results


def get_feed_summary():
    records = get_latest_feed_status()

    healthy = sum(
        row["status"] == "healthy"
        for row in records
    )

    failed = sum(
        row["status"] == "failed"
        for row in records
    )

    warnings = sum(
        row["status"] == "warning"
        for row in records
    )

    return {
        "tracked_feeds": len(records),
        "healthy": healthy,
        "warning": warnings,
        "failed": failed,
        "feeds": records,
        "checked_at": datetime.now(
            timezone.utc
        ).isoformat(),
    }

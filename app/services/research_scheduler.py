
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.services.orchestrator import run_research_cycle


DB_PATH = Path("storage/kitt.db")


def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def initialise_scheduler():
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS kitt_research_schedule (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 0,
                interval_minutes INTEGER NOT NULL DEFAULT 60,
                last_run_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(symbol, timeframe)
            )
        """)


def configure_schedule(
    symbol: str,
    timeframe: str,
    enabled: bool,
    interval_minutes: int = 60,
):
    symbol = symbol.upper()
    timeframe = timeframe.upper()
    interval_minutes = max(5, min(int(interval_minutes), 1440))
    now = datetime.now(timezone.utc).isoformat()

    initialise_scheduler()

    with _connect() as conn:
        conn.execute("""
            INSERT INTO kitt_research_schedule (
                symbol, timeframe, enabled, interval_minutes,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol, timeframe)
            DO UPDATE SET
                enabled = excluded.enabled,
                interval_minutes = excluded.interval_minutes,
                updated_at = excluded.updated_at
        """, (
            symbol,
            timeframe,
            1 if enabled else 0,
            interval_minutes,
            now,
            now,
        ))

    return get_schedules()


def get_schedules():
    initialise_scheduler()

    with _connect() as conn:
        rows = conn.execute("""
            SELECT * FROM kitt_research_schedule
            ORDER BY symbol, timeframe
        """).fetchall()

    return [dict(row) for row in rows]


def run_scheduled_research(
    symbol: str,
    timeframe: str,
    limit: int = 300,
):
    symbol = symbol.upper()
    timeframe = timeframe.upper()
    now = datetime.now(timezone.utc)

    initialise_scheduler()

    with _connect() as conn:
        row = conn.execute("""
            SELECT * FROM kitt_research_schedule
            WHERE symbol = ? AND timeframe = ?
        """, (symbol, timeframe)).fetchone()

        if not row:
            raise ValueError("No schedule has been configured.")

        if not row["enabled"]:
            raise ValueError("This research schedule is disabled.")

        if row["last_run_at"]:
            previous = datetime.fromisoformat(
                row["last_run_at"].replace("Z", "+00:00")
            )

            elapsed = (now - previous).total_seconds()
            minimum = row["interval_minutes"] * 60

            if elapsed < minimum:
                remaining = int(minimum - elapsed)
                raise ValueError(
                    f"Research interval has not elapsed. "
                    f"Try again in approximately {remaining} seconds."
                )

    result = run_research_cycle(
        symbol=symbol,
        timeframe=timeframe,
        limit=limit,
    )

    with _connect() as conn:
        conn.execute("""
            UPDATE kitt_research_schedule
            SET last_run_at = ?, updated_at = ?
            WHERE symbol = ? AND timeframe = ?
        """, (
            datetime.now(timezone.utc).isoformat(),
            datetime.now(timezone.utc).isoformat(),
            symbol,
            timeframe,
        ))

    return result

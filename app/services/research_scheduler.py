from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.services.orchestrator import run_research_cycle


DB_PATH = Path("storage/kitt.db")
SUPPORTED_SYMBOLS = {"EURUSD", "XAUUSD"}
SUPPORTED_TIMEFRAMES = {"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"}


def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def _normalise_identity(symbol: str, timeframe: str) -> tuple[str, str]:
    if not isinstance(symbol, str) or not isinstance(timeframe, str):
        raise ValueError("Symbol and timeframe must be strings.")
    symbol, timeframe = symbol.strip().upper(), timeframe.strip().upper()
    if symbol not in SUPPORTED_SYMBOLS:
        raise ValueError("Unsupported research instrument.")
    if timeframe not in SUPPORTED_TIMEFRAMES:
        raise ValueError("Unsupported research timeframe.")
    return symbol, timeframe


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
        # Seed continuous research once on a genuinely empty scheduler. Existing
        # operator choices are preserved. Setup publication is research-only;
        # demo/Long dispatch still requires its separate explicit activation.
        configured = conn.execute("SELECT COUNT(*) FROM kitt_research_schedule").fetchone()[0]
        if configured == 0:
            now = datetime.now(timezone.utc).isoformat()
            defaults = [
                (symbol, timeframe, 1, interval, now, now)
                for symbol in sorted(SUPPORTED_SYMBOLS)
                for timeframe, interval in (("M15", 15), ("H1", 30), ("H4", 60), ("D1", 240))
            ]
            conn.executemany("""
                INSERT INTO kitt_research_schedule (
                    symbol, timeframe, enabled, interval_minutes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
            """, defaults)


def configure_schedule(
    symbol: str,
    timeframe: str,
    enabled: bool,
    interval_minutes: int = 60,
):
    symbol, timeframe = _normalise_identity(symbol, timeframe)
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be a boolean.")
    if isinstance(interval_minutes, bool) or not isinstance(interval_minutes, int):
        raise ValueError("interval_minutes must be an integer.")
    if not 5 <= interval_minutes <= 1440:
        raise ValueError("interval_minutes must be between 5 and 1440.")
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
        """, (symbol, timeframe, 1 if enabled else 0,
              interval_minutes, now, now))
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
    source: str | None = None,
):
    symbol, timeframe = _normalise_identity(symbol, timeframe)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 30 <= limit <= 2000:
        raise ValueError("limit must be an integer between 30 and 2000.")
    now = datetime.now(timezone.utc)
    initialise_scheduler()

    # Claim the interval under a write lock before running research. This
    # prevents two API workers from launching the same due schedule at once.
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("""
            SELECT * FROM kitt_research_schedule
            WHERE symbol = ? AND timeframe = ?
        """, (symbol, timeframe)).fetchone()
        if not row:
            raise ValueError("No schedule has been configured.")
        if not row["enabled"]:
            raise ValueError("This research schedule is disabled.")
        previous_run_at = row["last_run_at"]
        if previous_run_at:
            try:
                previous = datetime.fromisoformat(
                    previous_run_at.replace("Z", "+00:00")
                )
                if previous.tzinfo is None:
                    previous = previous.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError) as exc:
                raise ValueError("Stored schedule timestamp is invalid.") from exc
            elapsed = (now - previous).total_seconds()
            minimum = row["interval_minutes"] * 60
            if elapsed < minimum:
                remaining = max(1, int(minimum - elapsed))
                raise ValueError(
                    f"Research interval has not elapsed. Try again in approximately {remaining} seconds."
                )
        claimed_at = now.isoformat()
        conn.execute("""
            UPDATE kitt_research_schedule
            SET last_run_at = ?, updated_at = ?
            WHERE symbol = ? AND timeframe = ?
        """, (claimed_at, claimed_at, symbol, timeframe))

    try:
        result = run_research_cycle(
            symbol=symbol, timeframe=timeframe, limit=limit, source=source,
        )
        from app.services.setup_engine import monitor_and_refresh_setups
        setup_monitor = monitor_and_refresh_setups(
            symbol, timeframe, limit, source=source,
        )
        if isinstance(result, dict):
            result["setup_monitor"] = setup_monitor
    except Exception:
        # Restore the previous successful-run timestamp so transient failures
        # do not consume the schedule interval. A process crash remains bounded
        # by the configured interval and can be retried afterwards.
        with _connect() as conn:
            conn.execute("""
                UPDATE kitt_research_schedule
                SET last_run_at = ?, updated_at = ?
                WHERE symbol = ? AND timeframe = ? AND last_run_at = ?
            """, (previous_run_at, datetime.now(timezone.utc).isoformat(),
                  symbol, timeframe, claimed_at))
        raise

    finished_at = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute("""
            UPDATE kitt_research_schedule
            SET last_run_at = ?, updated_at = ?
            WHERE symbol = ? AND timeframe = ? AND last_run_at = ?
        """, (finished_at, finished_at, symbol, timeframe, claimed_at))
    return result

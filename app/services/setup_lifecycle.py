
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "storage" / "kitt.db"

VALID_STATUSES = {
    "WAIT",
    "PENDING",
    "ACTIVE",
    "INVALIDATED",
    "EXPIRED",
    "COMPLETED",
}

ALLOWED_TRANSITIONS = {
    "WAIT": {"INVALIDATED", "EXPIRED"},
    "PENDING": {"ACTIVE", "INVALIDATED", "EXPIRED"},
    "ACTIVE": {"INVALIDATED", "EXPIRED", "COMPLETED"},
    "INVALIDATED": set(),
    "EXPIRED": set(),
    "COMPLETED": set(),
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(
        str(DB_PATH),
        timeout=20,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")

    return conn


def initialise_setup_lifecycle():
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS kitt_setup_lifecycle (
                setup_id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                direction TEXT NOT NULL,
                status TEXT NOT NULL,
                setup_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS kitt_setup_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                setup_id TEXT NOT NULL,
                previous_status TEXT,
                new_status TEXT NOT NULL,
                reason TEXT,
                created_at TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_setup_events_setup_created
            ON kitt_setup_events(setup_id, created_at)
        """)


def _decode(row):
    if row is None:
        return None

    result = dict(row)

    try:
        result["setup"] = json.loads(
            result.pop("setup_json")
        )
    except (TypeError, json.JSONDecodeError):
        result["setup"] = {}

    return result


def create_setup(
    setup_id: str,
    symbol: str,
    timeframe: str,
    direction: str,
    setup_data: dict[str, Any],
):
    if not all([setup_id, symbol, timeframe, direction]):
        raise ValueError(
            "Setup ID, symbol, timeframe and direction are required."
        )

    symbol = symbol.upper()
    timeframe = timeframe.upper()
    direction = direction.upper()

    if symbol not in {"EURUSD", "XAUUSD"}:
        raise ValueError("Unsupported setup instrument.")

    if direction not in {"BUY", "SELL", "WAIT"}:
        raise ValueError("Direction must be BUY, SELL or WAIT.")

    if not isinstance(setup_data, dict):
        raise ValueError("Setup data must be an object.")

    supplied_status = str(
        setup_data.get("status", "")
    ).upper()

    if direction == "WAIT" or supplied_status == "WAIT":
        initial_status = "WAIT"
    elif supplied_status in {"PENDING", "ACTIVE"}:
        initial_status = supplied_status
    else:
        initial_status = "PENDING"

    initialise_setup_lifecycle()
    now = _now()
    encoded = json.dumps(
        setup_data,
        sort_keys=True,
        default=str,
    )

    with _connect() as conn:
        existing = conn.execute("""
            SELECT setup_id
            FROM kitt_setup_lifecycle
            WHERE setup_id = ?
        """, (setup_id,)).fetchone()

        if existing:
            return get_setup(setup_id)

        conn.execute("""
            INSERT INTO kitt_setup_lifecycle (
                setup_id,
                symbol,
                timeframe,
                direction,
                status,
                setup_json,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            setup_id,
            symbol,
            timeframe,
            direction,
            initial_status,
            encoded,
            now,
            now,
        ))

        conn.execute("""
            INSERT INTO kitt_setup_events (
                setup_id,
                previous_status,
                new_status,
                reason,
                created_at
            )
            VALUES (?, NULL, ?, ?, ?)
        """, (
            setup_id,
            initial_status,
            "Setup registered in research lifecycle.",
            now,
        ))

    return get_setup(setup_id)


def get_setup(setup_id: str):
    initialise_setup_lifecycle()

    with _connect() as conn:
        row = conn.execute("""
            SELECT *
            FROM kitt_setup_lifecycle
            WHERE setup_id = ?
        """, (setup_id,)).fetchone()

    return _decode(row)


def transition_setup(
    setup_id: str,
    new_status: str,
    reason: str,
):
    new_status = new_status.upper()

    if new_status not in VALID_STATUSES:
        raise ValueError("Unknown setup status.")

    if not reason or not reason.strip():
        raise ValueError("A transition reason is required.")

    initialise_setup_lifecycle()
    now = _now()

    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")

        row = conn.execute("""
            SELECT status
            FROM kitt_setup_lifecycle
            WHERE setup_id = ?
        """, (setup_id,)).fetchone()

        if not row:
            raise ValueError("Setup not found.")

        previous = row["status"]

        if new_status not in ALLOWED_TRANSITIONS.get(previous, set()):
            raise ValueError(
                f"Transition from {previous} to "
                f"{new_status} is not allowed."
            )

        conn.execute("""
            UPDATE kitt_setup_lifecycle
            SET status = ?, updated_at = ?
            WHERE setup_id = ?
        """, (
            new_status,
            now,
            setup_id,
        ))

        conn.execute("""
            INSERT INTO kitt_setup_events (
                setup_id,
                previous_status,
                new_status,
                reason,
                created_at
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            setup_id,
            previous,
            new_status,
            reason.strip()[:500],
            now,
        ))

        # Keep the generated-setup table synchronised when present.
        table_exists = conn.execute("""
            SELECT 1
            FROM sqlite_master
            WHERE type = 'table'
              AND name = 'kitt_research_setups'
        """).fetchone()

        if table_exists:
            conn.execute("""
                UPDATE kitt_research_setups
                SET status = ?, updated_at = ?
                WHERE id = ?
            """, (
                new_status,
                now,
                setup_id,
            ))

        conn.commit()

    return get_setup(setup_id)


def list_setups(
    status: str | None = None,
    limit: int = 100,
):
    initialise_setup_lifecycle()
    limit = max(1, min(int(limit), 500))

    with _connect() as conn:
        if status:
            status = status.upper()

            if status not in VALID_STATUSES:
                raise ValueError("Unknown setup status.")

            rows = conn.execute("""
                SELECT *
                FROM kitt_setup_lifecycle
                WHERE status = ?
                ORDER BY updated_at DESC
                LIMIT ?
            """, (
                status,
                limit,
            )).fetchall()
        else:
            rows = conn.execute("""
                SELECT *
                FROM kitt_setup_lifecycle
                ORDER BY updated_at DESC
                LIMIT ?
            """, (limit,)).fetchall()

    return [_decode(row) for row in rows]


def setup_events(setup_id: str):
    initialise_setup_lifecycle()

    with _connect() as conn:
        rows = conn.execute("""
            SELECT *
            FROM kitt_setup_events
            WHERE setup_id = ?
            ORDER BY created_at ASC, id ASC
        """, (setup_id,)).fetchall()

    return [dict(row) for row in rows]


def expire_generated_setups(now: str | None = None) -> int:
    """
    Expire generated setups and their lifecycle records together.

    Both tables use the same SQLite database. The transaction ensures
    that a setup cannot expire in one table while remaining active in
    the other.
    """
    initialise_setup_lifecycle()

    timestamp = now or _now()

    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")

        table_exists = conn.execute("""
            SELECT 1
            FROM sqlite_master
            WHERE type = 'table'
              AND name = 'kitt_research_setups'
        """).fetchone()

        if not table_exists:
            conn.commit()
            return 0

        rows = conn.execute("""
            SELECT id
            FROM kitt_research_setups
            WHERE status IN ('PENDING', 'WAIT', 'ACTIVE')
              AND expires_at <= ?
        """, (timestamp,)).fetchall()

        expired_count = 0

        for item in rows:
            setup_id = item["id"]

            lifecycle = conn.execute("""
                SELECT status
                FROM kitt_setup_lifecycle
                WHERE setup_id = ?
            """, (setup_id,)).fetchone()

            if lifecycle:
                previous = lifecycle["status"]

                if "EXPIRED" in ALLOWED_TRANSITIONS.get(
                    previous,
                    set(),
                ):
                    conn.execute("""
                        UPDATE kitt_setup_lifecycle
                        SET status = 'EXPIRED',
                            updated_at = ?
                        WHERE setup_id = ?
                    """, (timestamp, setup_id))

                    conn.execute("""
                        INSERT INTO kitt_setup_events (
                            setup_id,
                            previous_status,
                            new_status,
                            reason,
                            created_at
                        )
                        VALUES (?, ?, 'EXPIRED', ?, ?)
                    """, (
                        setup_id,
                        previous,
                        "Setup expiry time was reached.",
                        timestamp,
                    ))

            cursor = conn.execute("""
                UPDATE kitt_research_setups
                SET status = 'EXPIRED',
                    updated_at = ?
                WHERE id = ?
                  AND status IN ('PENDING', 'WAIT', 'ACTIVE')
            """, (timestamp, setup_id))

            expired_count += cursor.rowcount

        conn.commit()

    return expired_count

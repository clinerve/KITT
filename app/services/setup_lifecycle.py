
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


DB_PATH = Path("storage/kitt.db")

VALID_STATUSES = {
    "PENDING",
    "ACTIVE",
    "INVALIDATED",
    "EXPIRED",
    "COMPLETED",
}

ALLOWED_TRANSITIONS = {
    "PENDING": {"ACTIVE", "INVALIDATED", "EXPIRED"},
    "ACTIVE": {"INVALIDATED", "EXPIRED", "COMPLETED"},
    "INVALIDATED": set(),
    "EXPIRED": set(),
    "COMPLETED": set(),
}


def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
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


def create_setup(
    setup_id: str,
    symbol: str,
    timeframe: str,
    direction: str,
    setup_data: dict,
):
    if not all([setup_id, symbol, timeframe, direction]):
        raise ValueError("Setup ID, symbol, timeframe and direction are required.")
    if direction.upper() not in {"BUY", "SELL", "WAIT"}:
        raise ValueError("Direction must be BUY, SELL or WAIT.")

    initialise_setup_lifecycle()
    now = datetime.now(timezone.utc).isoformat()

    with _connect() as conn:
        conn.execute("""
            INSERT INTO kitt_setup_lifecycle (
                setup_id, symbol, timeframe, direction, status,
                setup_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 'PENDING', ?, ?, ?)
        """, (
            setup_id,
            symbol.upper(),
            timeframe.upper(),
            direction.upper(),
            json.dumps(setup_data, sort_keys=True),
            now,
            now,
        ))
        conn.execute("""
            INSERT INTO kitt_setup_events (
                setup_id, previous_status, new_status, reason, created_at
            ) VALUES (?, NULL, 'PENDING', 'Setup created', ?)
        """, (setup_id, now))

    return get_setup(setup_id)


def get_setup(setup_id: str):
    initialise_setup_lifecycle()
    with _connect() as conn:
        row = conn.execute("""
            SELECT * FROM kitt_setup_lifecycle WHERE setup_id = ?
        """, (setup_id,)).fetchone()

    if not row:
        return None

    result = dict(row)
    result["setup"] = json.loads(result.pop("setup_json"))
    return result


def transition_setup(setup_id: str, new_status: str, reason: str):
    new_status = new_status.upper()
    if new_status not in VALID_STATUSES:
        raise ValueError("Unknown setup status.")

    initialise_setup_lifecycle()
    now = datetime.now(timezone.utc).isoformat()

    with _connect() as conn:
        row = conn.execute("""
            SELECT status FROM kitt_setup_lifecycle WHERE setup_id = ?
        """, (setup_id,)).fetchone()

        if not row:
            raise ValueError("Setup not found.")

        previous = row["status"]
        if new_status not in ALLOWED_TRANSITIONS[previous]:
            raise ValueError(
                f"Transition from {previous} to {new_status} is not allowed."
            )

        conn.execute("""
            UPDATE kitt_setup_lifecycle
            SET status = ?, updated_at = ?
            WHERE setup_id = ?
        """, (new_status, now, setup_id))

        conn.execute("""
            INSERT INTO kitt_setup_events (
                setup_id, previous_status, new_status, reason, created_at
            ) VALUES (?, ?, ?, ?, ?)
        """, (setup_id, previous, new_status, reason, now))

    return get_setup(setup_id)


def list_setups(status: str | None = None, limit: int = 100):
    initialise_setup_lifecycle()
    limit = max(1, min(int(limit), 500))

    with _connect() as conn:
        if status:
            rows = conn.execute("""
                SELECT * FROM kitt_setup_lifecycle
                WHERE status = ?
                ORDER BY updated_at DESC LIMIT ?
            """, (status.upper(), limit)).fetchall()
        else:
            rows = conn.execute("""
                SELECT * FROM kitt_setup_lifecycle
                ORDER BY updated_at DESC LIMIT ?
            """, (limit,)).fetchall()

    results = []
    for row in rows:
        item = dict(row)
        item["setup"] = json.loads(item.pop("setup_json"))
        results.append(item)
    return results


def setup_events(setup_id: str):
    initialise_setup_lifecycle()
    with _connect() as conn:
        rows = conn.execute("""
            SELECT * FROM kitt_setup_events
            WHERE setup_id = ?
            ORDER BY created_at ASC
        """, (setup_id,)).fetchall()
    return [dict(row) for row in rows]

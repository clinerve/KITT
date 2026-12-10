from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import sqlite3
from typing import Any

from app.db.database import get_connection


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def _hash(value: Any) -> str:
    return sha256(_canonical(value).encode("utf-8")).hexdigest()


def initialize_research_audit_schema() -> None:
    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS research_audit_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                aggregate_type TEXT NOT NULL,
                aggregate_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                event_json TEXT NOT NULL,
                previous_event_hash TEXT,
                event_hash TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_research_audit_aggregate
            ON research_audit_events(aggregate_type, aggregate_id, event_id)
        """)


def append_research_audit_event(aggregate_type: str, aggregate_id: str,
                                event_type: str, details: dict | None = None) -> dict:
    if not all(isinstance(value, str) and value.strip() for value in
               (aggregate_type, aggregate_id, event_type)):
        raise ValueError("Audit event identity fields are required.")
    if details is not None and not isinstance(details, dict):
        raise ValueError("Audit event details must be an object.")
    initialize_research_audit_schema()
    created_at = datetime.now(timezone.utc).isoformat()
    with get_connection() as connection:
        # Serialize the read-previous-hash + insert pair. Without this write
        # reservation, concurrent writers can create two children of one hash.
        connection.execute("BEGIN IMMEDIATE")
        previous = connection.execute(
            "SELECT event_hash FROM research_audit_events ORDER BY event_id DESC LIMIT 1"
        ).fetchone()
        previous_hash = previous["event_hash"] if previous else None
        event = {
            "aggregate_type": aggregate_type, "aggregate_id": aggregate_id,
            "event_type": event_type, "details": details or {},
            "previous_event_hash": previous_hash, "created_at": created_at,
        }
        event_hash = _hash(event)
        connection.execute("""
            INSERT INTO research_audit_events
            (aggregate_type, aggregate_id, event_type, event_json,
             previous_event_hash, event_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (aggregate_type, aggregate_id, event_type, _canonical(event),
              previous_hash, event_hash, created_at))
    return {"event_hash": event_hash, "created_at": created_at}


def verify_research_audit_chain() -> dict:
    initialize_research_audit_schema()
    with get_connection() as connection:
        rows = connection.execute("""
            SELECT event_id, event_json, previous_event_hash, event_hash
            FROM research_audit_events ORDER BY event_id
        """).fetchall()
    previous_hash = None
    for row in rows:
        try:
            event = json.loads(row["event_json"])
        except (TypeError, json.JSONDecodeError) as exc:
            raise sqlite3.DatabaseError("Research audit event is invalid.") from exc
        if (event.get("previous_event_hash") != previous_hash
                or row["previous_event_hash"] != previous_hash
                or _hash(event) != row["event_hash"]):
            raise sqlite3.DatabaseError("Research audit chain integrity verification failed.")
        previous_hash = row["event_hash"]
    return {"valid": True, "event_count": len(rows), "head_hash": previous_hash}


def list_research_audit_events(aggregate_type: str, aggregate_id: str,
                               limit: int = 100) -> dict:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500.")
    verify_research_audit_chain()
    with get_connection() as connection:
        rows = connection.execute("""
            SELECT event_id, event_type, event_json, event_hash, created_at
            FROM research_audit_events
            WHERE aggregate_type = ? AND aggregate_id = ?
            ORDER BY event_id DESC LIMIT ?
        """, (aggregate_type, aggregate_id, limit)).fetchall()
    return {"items": [
        {"event_id": row["event_id"], "event_type": row["event_type"],
         "details": json.loads(row["event_json"]).get("details", {}),
         "event_hash": row["event_hash"], "created_at": row["created_at"]}
        for row in rows
    ], "count": len(rows)}

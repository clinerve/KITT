from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any

from app.db.database import get_connection
from app.services.research_audit import append_research_audit_event


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def initialise_research_history_schema() -> None:
    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS research_cycles (
                cycle_id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                status TEXT NOT NULL,
                generated_at TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                payload_sha256 TEXT
            )
        """)
        columns = {row["name"] for row in connection.execute(
            "PRAGMA table_info(research_cycles)"
        ).fetchall()}
        if "payload_sha256" not in columns:
            connection.execute("ALTER TABLE research_cycles ADD COLUMN payload_sha256 TEXT")
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_research_cycles_created
            ON research_cycles(created_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_research_cycles_instrument
            ON research_cycles(symbol, timeframe, created_at DESC)
        """)


def persist_research_cycle(report: dict[str, Any]) -> dict[str, Any]:
    required = ("cycle_id", "symbol", "timeframe", "status", "generated_at")
    if not isinstance(report, dict) or any(not report.get(key) for key in required):
        raise ValueError("Research cycle report is missing required identity fields.")
    initialise_research_history_schema()
    payload = _canonical(report)
    payload_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    with get_connection() as connection:
        cursor = connection.execute("""
            INSERT OR IGNORE INTO research_cycles
            (cycle_id, symbol, timeframe, status, generated_at, payload_json, payload_sha256)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (report["cycle_id"], report["symbol"], report["timeframe"],
              report["status"], report["generated_at"], payload, payload_hash))
        row = connection.execute("""
            SELECT payload_json, payload_sha256 FROM research_cycles WHERE cycle_id = ?
        """, (report["cycle_id"],)).fetchone()
    if row is None:
        raise sqlite3.DatabaseError("Research cycle persistence failed.")
    saved_hash = hashlib.sha256(_canonical(json.loads(row["payload_json"])).encode("utf-8")).hexdigest()
    if row["payload_sha256"] and saved_hash != row["payload_sha256"]:
        raise sqlite3.DatabaseError("Stored research cycle integrity verification failed.")
    if saved_hash != payload_hash:
        raise ValueError("Research cycle ID already exists with different report content.")
    if cursor.rowcount == 1:
        append_research_audit_event(
            "research_cycle", str(report["cycle_id"]), "created",
            {"payload_sha256": payload_hash, "symbol": report["symbol"],
             "timeframe": report["timeframe"], "status": report["status"]},
        )
    return {
        "persisted": True,
        "cycle_id": report["cycle_id"],
        "deduplicated": cursor.rowcount == 0,
        "integrity": {
            "status": "verified" if row["payload_sha256"] else "legacy_unverified",
            "payload_sha256": row["payload_sha256"],
        },
    }


def list_research_cycles(symbol: str | None = None,
                         timeframe: str | None = None,
                         limit: int = 50) -> list[dict[str, Any]]:
    initialise_research_history_schema()
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200.")
    clauses: list[str] = []
    values: list[Any] = []
    if symbol:
        clauses.append("symbol = ?")
        values.append(symbol.strip().upper())
    if timeframe:
        clauses.append("timeframe = ?")
        values.append(timeframe.strip().upper())
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    values.append(limit)
    with get_connection() as connection:
        rows = connection.execute(f"""
            SELECT cycle_id, symbol, timeframe, status, generated_at, created_at
            FROM research_cycles {where}
            ORDER BY created_at DESC, rowid DESC LIMIT ?
        """, values).fetchall()
    return [dict(row) for row in rows]


def get_research_cycle(cycle_id: str) -> dict[str, Any] | None:
    if not cycle_id or len(cycle_id) > 120:
        return None
    initialise_research_history_schema()
    with get_connection() as connection:
        row = connection.execute(
            "SELECT payload_json, payload_sha256 FROM research_cycles WHERE cycle_id = ?",
            (cycle_id,),
        ).fetchone()
    if row is None:
        return None
    try:
        payload = json.loads(row["payload_json"])
    except (TypeError, json.JSONDecodeError) as exc:
        raise sqlite3.DatabaseError("Stored research cycle payload is invalid.") from exc
    if not isinstance(payload, dict):
        raise sqlite3.DatabaseError("Stored research cycle payload is invalid.")
    actual_hash = hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()
    if row["payload_sha256"] and actual_hash != row["payload_sha256"]:
        raise sqlite3.DatabaseError("Stored research cycle integrity verification failed.")
    payload["integrity"] = {
        "status": "verified" if row["payload_sha256"] else "legacy_unverified",
        "payload_sha256": row["payload_sha256"],
    }
    return payload

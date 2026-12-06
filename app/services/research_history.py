from __future__ import annotations
import json
import sqlite3
from typing import Any
from app.db.database import get_connection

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
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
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
    if any(not report.get(key) for key in required):
        raise ValueError("Research cycle report is missing required identity fields.")
    initialise_research_history_schema()
    payload = json.dumps(report, sort_keys=True, separators=(",", ":"), default=str)
    with get_connection() as connection:
        connection.execute("""
            INSERT INTO research_cycles
            (cycle_id, symbol, timeframe, status, generated_at, payload_json)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (report["cycle_id"], report["symbol"], report["timeframe"],
              report["status"], report["generated_at"], payload))
    return {"persisted": True, "cycle_id": report["cycle_id"]}

def list_research_cycles(symbol: str | None = None,
                         timeframe: str | None = None,
                         limit: int = 50) -> list[dict[str, Any]]:
    initialise_research_history_schema()
    limit = max(1, min(int(limit), 200))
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
            "SELECT payload_json FROM research_cycles WHERE cycle_id = ?",
            (cycle_id,),
        ).fetchone()
    if row is None:
        return None
    try:
        payload = json.loads(row["payload_json"])
    except (TypeError, json.JSONDecodeError) as exc:
        raise sqlite3.DatabaseError("Stored research cycle payload is invalid.") from exc
    return payload if isinstance(payload, dict) else None

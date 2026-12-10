"""Idempotency ledger for research scans keyed to a confirmed closed candle."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from app.db.database import get_connection


LEASE_SECONDS = 600


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _scan_id(source: str, symbol: str, timeframe: str, candle_timestamp: str) -> str:
    identity = "|".join((source, symbol, timeframe, candle_timestamp))
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _initialise() -> None:
    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS kitt_research_scan_ledger (
                scan_id TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                candle_timestamp TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('processing', 'completed', 'failed')),
                attempts INTEGER NOT NULL DEFAULT 1,
                lease_token TEXT,
                started_at TEXT NOT NULL,
                completed_at TEXT,
                updated_at TEXT NOT NULL,
                result_json TEXT,
                error TEXT,
                UNIQUE(source, symbol, timeframe, candle_timestamp)
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_kitt_scan_ledger_recent
            ON kitt_research_scan_ledger(symbol, timeframe, updated_at DESC)
        """)


def claim_research_scan(
    source: str,
    symbol: str,
    timeframe: str,
    candle_timestamp: str,
    lease_seconds: int = LEASE_SECONDS,
) -> dict[str, Any]:
    """Atomically claim a candle scan, or return its existing state/result."""
    values = (source, symbol, timeframe, candle_timestamp)
    if any(not isinstance(value, str) or not value.strip() for value in values):
        raise ValueError("Scan source, instrument, timeframe and candle timestamp are required.")
    if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int):
        raise ValueError("Scan lease must be an integer.")
    lease_seconds = max(60, min(lease_seconds, 3600))

    _initialise()
    scan_id = _scan_id(source, symbol, timeframe, candle_timestamp)
    now = _now()
    now_text = _iso(now)
    token = uuid.uuid4().hex

    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT * FROM kitt_research_scan_ledger WHERE scan_id = ?",
            (scan_id,),
        ).fetchone()

        if row and row["status"] == "completed":
            try:
                previous_result = json.loads(row["result_json"] or "null")
            except json.JSONDecodeError:
                previous_result = None
            connection.commit()
            return {
                "claimed": False,
                "state": "completed",
                "scan_id": scan_id,
                "attempts": row["attempts"],
                "result": previous_result,
            }

        if row and row["status"] == "processing":
            try:
                started = datetime.fromisoformat(row["started_at"].replace("Z", "+00:00"))
                if started.tzinfo is None:
                    started = started.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                started = now - timedelta(seconds=lease_seconds + 1)

            if now - started.astimezone(timezone.utc) < timedelta(seconds=lease_seconds):
                connection.commit()
                return {
                    "claimed": False,
                    "state": "processing",
                    "scan_id": scan_id,
                    "attempts": row["attempts"],
                }

        if row:
            connection.execute("""
                UPDATE kitt_research_scan_ledger
                SET status = 'processing',
                    attempts = attempts + 1,
                    lease_token = ?,
                    started_at = ?,
                    completed_at = NULL,
                    updated_at = ?,
                    result_json = NULL,
                    error = NULL
                WHERE scan_id = ?
            """, (token, now_text, now_text, scan_id))
            attempts = row["attempts"] + 1
        else:
            connection.execute("""
                INSERT INTO kitt_research_scan_ledger (
                    scan_id, source, symbol, timeframe, candle_timestamp,
                    status, attempts, lease_token, started_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, 'processing', 1, ?, ?, ?)
            """, (
                scan_id, source, symbol, timeframe, candle_timestamp,
                token, now_text, now_text,
            ))
            attempts = 1

        connection.commit()

    return {
        "claimed": True,
        "state": "processing",
        "scan_id": scan_id,
        "lease_token": token,
        "attempts": attempts,
    }


def complete_research_scan(scan_id: str, lease_token: str, result: dict[str, Any]) -> None:
    if not isinstance(result, dict):
        raise ValueError("Completed scan result must be an object.")
    encoded = json.dumps(result, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)
    now = _iso(_now())
    with get_connection() as connection:
        cursor = connection.execute("""
            UPDATE kitt_research_scan_ledger
            SET status = 'completed',
                completed_at = ?,
                updated_at = ?,
                result_json = ?,
                error = NULL,
                lease_token = NULL
            WHERE scan_id = ?
              AND status = 'processing'
              AND lease_token = ?
        """, (now, now, encoded, scan_id, lease_token))
        if cursor.rowcount != 1:
            raise RuntimeError("Scan lease is no longer owned; result was not committed.")


def fail_research_scan(scan_id: str, lease_token: str, error: str) -> None:
    now = _iso(_now())
    with get_connection() as connection:
        connection.execute("""
            UPDATE kitt_research_scan_ledger
            SET status = 'failed',
                updated_at = ?,
                error = ?,
                lease_token = NULL
            WHERE scan_id = ?
              AND status = 'processing'
              AND lease_token = ?
        """, (now, str(error)[:500], scan_id, lease_token))


def list_research_scans(
    symbol: str | None = None,
    timeframe: str | None = None,
    source: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ValueError("Scan history limit must be an integer.")
    limit = max(1, min(limit, 200))
    _initialise()
    clauses = []
    values: list[Any] = []
    for column, value in (("symbol", symbol), ("timeframe", timeframe), ("source", source)):
        if value:
            clauses.append(f"{column} = ?")
            values.append(value.strip().upper() if column != "source" else value.strip())
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    values.append(limit)
    with get_connection() as connection:
        rows = connection.execute(f"""
            SELECT scan_id, source, symbol, timeframe, candle_timestamp,
                   status, attempts, started_at, completed_at, updated_at, error
            FROM kitt_research_scan_ledger
            {where}
            ORDER BY updated_at DESC
            LIMIT ?
        """, values).fetchall()
    return [dict(row) for row in rows]

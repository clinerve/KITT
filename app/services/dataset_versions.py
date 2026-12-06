from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import sqlite3
from typing import Any

from app.db.database import get_connection
from app.intelligence.dataset_provenance import build_dataset_provenance
from app.intelligence.historical_replay import _fingerprint


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def _snapshot_fingerprint(candles: list[dict]) -> str:
    return sha256(_canonical(candles).encode("utf-8")).hexdigest()


def initialize_dataset_version_schema() -> None:
    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS research_dataset_versions (
                dataset_version_id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                source_label TEXT NOT NULL,
                dataset_fingerprint TEXT NOT NULL,
                provenance_fingerprint TEXT NOT NULL,
                snapshot_fingerprint TEXT NOT NULL,
                row_count INTEGER NOT NULL,
                first_timestamp TEXT NOT NULL,
                last_timestamp TEXT NOT NULL,
                provenance_json TEXT NOT NULL,
                snapshot_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_dataset_versions_market
            ON research_dataset_versions(symbol, timeframe, created_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_dataset_versions_dataset
            ON research_dataset_versions(dataset_fingerprint)
        """)


def persist_dataset_version(
    candles: list[dict], symbol: str, timeframe: str, source: str, provenance: dict
) -> dict:
    if not isinstance(candles, list) or not candles:
        raise ValueError("A non-empty candle snapshot is required.")
    if not isinstance(provenance, dict):
        raise ValueError("Dataset provenance must be an object.")
    symbol = str(symbol).upper().strip()
    timeframe = str(timeframe).upper().strip()
    source = str(source).strip()
    if symbol not in {"EURUSD", "XAUUSD"}:
        raise ValueError("Unsupported dataset instrument.")
    if timeframe not in {"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"} or not source:
        raise ValueError("A supported timeframe and non-empty source are required.")
    normalized = []
    for index, row in enumerate(candles):
        if not isinstance(row, dict):
            raise ValueError(f"Snapshot row {index} must be an object.")
        normalized.append(dict(row))
    dataset_fingerprint = _fingerprint(normalized, symbol, timeframe, source)
    expected_provenance = build_dataset_provenance(
        normalized, symbol, timeframe, source, dataset_fingerprint
    )
    if provenance != expected_provenance:
        raise ValueError("Dataset provenance does not match the normalized snapshot.")
    provenance_fingerprint = expected_provenance["provenance_fingerprint"]
    snapshot_json = _canonical(normalized)
    snapshot_fingerprint = _snapshot_fingerprint(normalized)
    identity = {
        "symbol": symbol, "timeframe": timeframe, "source": source,
        "dataset_fingerprint": dataset_fingerprint,
        "provenance_fingerprint": provenance_fingerprint,
        "snapshot_fingerprint": snapshot_fingerprint,
    }
    version_id = sha256(_canonical(identity).encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc).isoformat()
    initialize_dataset_version_schema()
    with get_connection() as connection:
        cursor = connection.execute("""
            INSERT OR IGNORE INTO research_dataset_versions (
                dataset_version_id, symbol, timeframe, source_label,
                dataset_fingerprint, provenance_fingerprint, snapshot_fingerprint,
                row_count, first_timestamp, last_timestamp, provenance_json,
                snapshot_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            version_id, symbol, timeframe, source, dataset_fingerprint,
            provenance_fingerprint, snapshot_fingerprint, len(normalized),
            str(normalized[0].get("timestamp", "")),
            str(normalized[-1].get("timestamp", "")),
            _canonical(expected_provenance), snapshot_json, now,
        ))
        row = connection.execute(
            "SELECT created_at FROM research_dataset_versions WHERE dataset_version_id = ?",
            (version_id,),
        ).fetchone()
    if row is None:
        raise sqlite3.DatabaseError("Dataset version persistence failed.")
    return {
        **identity,
        "dataset_version_id": version_id,
        "row_count": len(normalized),
        "created_at": row["created_at"],
        "deduplicated": cursor.rowcount == 0,
        "immutable": True,
    }


def list_dataset_versions(
    symbol: str | None = None, timeframe: str | None = None, limit: int = 50
) -> dict:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200.")
    clauses = []
    values: list[Any] = []
    if symbol:
        symbol = str(symbol).strip().upper()
        if symbol not in {"EURUSD", "XAUUSD"}:
            raise ValueError("Unsupported dataset instrument.")
        clauses.append("symbol = ?")
        values.append(symbol)
    if timeframe:
        timeframe = str(timeframe).strip().upper()
        if timeframe not in {"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"}:
            raise ValueError("Unsupported dataset timeframe.")
        clauses.append("timeframe = ?")
        values.append(timeframe)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    values.append(limit)
    initialize_dataset_version_schema()
    with get_connection() as connection:
        rows = connection.execute(f"""
            SELECT dataset_version_id, symbol, timeframe, source_label,
                   dataset_fingerprint, provenance_fingerprint, snapshot_fingerprint,
                   row_count, first_timestamp, last_timestamp, created_at
            FROM research_dataset_versions {where}
            ORDER BY created_at DESC, dataset_version_id DESC LIMIT ?
        """, values).fetchall()
    return {"items": [dict(row) for row in rows], "count": len(rows)}


def get_dataset_version(dataset_version_id: str) -> dict | None:
    if not isinstance(dataset_version_id, str) or len(dataset_version_id) != 64:
        return None
    initialize_dataset_version_schema()
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM research_dataset_versions WHERE dataset_version_id = ?",
            (dataset_version_id,),
        ).fetchone()
    if row is None:
        return None
    try:
        candles = json.loads(row["snapshot_json"])
        provenance = json.loads(row["provenance_json"])
    except (TypeError, json.JSONDecodeError) as exc:
        raise sqlite3.DatabaseError("Stored dataset version is invalid.") from exc
    if not isinstance(candles, list) or not candles or any(not isinstance(item, dict) for item in candles):
        raise sqlite3.DatabaseError("Stored dataset snapshot is invalid.")
    symbol, timeframe, source = row["symbol"], row["timeframe"], row["source_label"]
    snapshot_fingerprint = _snapshot_fingerprint(candles)
    dataset_fingerprint = _fingerprint(candles, symbol, timeframe, source)
    expected_provenance = build_dataset_provenance(
        candles, symbol, timeframe, source, dataset_fingerprint
    )
    identity = {
        "symbol": symbol, "timeframe": timeframe, "source": source,
        "dataset_fingerprint": dataset_fingerprint,
        "provenance_fingerprint": expected_provenance["provenance_fingerprint"],
        "snapshot_fingerprint": snapshot_fingerprint,
    }
    expected_version_id = sha256(_canonical(identity).encode("utf-8")).hexdigest()
    if (
        snapshot_fingerprint != row["snapshot_fingerprint"]
        or dataset_fingerprint != row["dataset_fingerprint"]
        or expected_provenance != provenance
        or expected_provenance["provenance_fingerprint"] != row["provenance_fingerprint"]
        or len(candles) != row["row_count"]
        or str(candles[0].get("timestamp", "")) != row["first_timestamp"]
        or str(candles[-1].get("timestamp", "")) != row["last_timestamp"]
        or expected_version_id != row["dataset_version_id"]
    ):
        raise sqlite3.DatabaseError("Stored dataset version failed lineage integrity verification.")
    return {
        "dataset_version_id": row["dataset_version_id"],
        "symbol": row["symbol"], "timeframe": row["timeframe"],
        "source_label": row["source_label"],
        "dataset_fingerprint": row["dataset_fingerprint"],
        "provenance_fingerprint": row["provenance_fingerprint"],
        "snapshot_fingerprint": snapshot_fingerprint,
        "row_count": row["row_count"],
        "first_timestamp": row["first_timestamp"],
        "last_timestamp": row["last_timestamp"],
        "provenance": provenance, "candles": candles,
        "created_at": row["created_at"], "immutable": True,
        "snapshot_verified": True, "provenance_verified": True,
    }

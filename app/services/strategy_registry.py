
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DB_PATH = Path("storage/kitt.db")


def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def initialise_registry():
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS kitt_strategy_versions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                strategy_name TEXT NOT NULL,
                version TEXT NOT NULL,
                fingerprint TEXT NOT NULL,
                definition_json TEXT NOT NULL,
                status TEXT NOT NULL,
                validation_json TEXT,
                created_at TEXT NOT NULL,
                UNIQUE(strategy_name, version)
            )
        """)


def _fingerprint(definition: dict) -> str:
    encoded = json.dumps(
        definition, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def register_strategy(
    strategy_name: str,
    version: str,
    definition: dict[str, Any],
):
    if not strategy_name.strip() or not version.strip():
        raise ValueError("Strategy name and version are required.")
    if not isinstance(definition, dict) or not definition:
        raise ValueError("A non-empty strategy definition is required.")

    initialise_registry()
    fingerprint = _fingerprint(definition)
    now = datetime.now(timezone.utc).isoformat()

    with _connect() as conn:
        existing = conn.execute("""
            SELECT fingerprint FROM kitt_strategy_versions
            WHERE strategy_name = ? AND version = ?
        """, (strategy_name, version)).fetchone()

        if existing:
            if existing["fingerprint"] != fingerprint:
                raise ValueError(
                    "This strategy version already exists with different content. "
                    "Create a new version instead."
                )
            return get_strategy(strategy_name, version)

        conn.execute("""
            INSERT INTO kitt_strategy_versions (
                strategy_name, version, fingerprint, definition_json,
                status, created_at
            ) VALUES (?, ?, ?, ?, 'draft', ?)
        """, (
            strategy_name,
            version,
            fingerprint,
            json.dumps(definition, sort_keys=True),
            now,
        ))

    return get_strategy(strategy_name, version)


def update_strategy_status(
    strategy_name: str,
    version: str,
    status: str,
    validation: dict | None = None,
):
    allowed = {"draft", "validated", "retired"}
    if status not in allowed:
        raise ValueError("Status must be draft, validated, or retired.")

    if status == "validated":
        if not validation or validation.get("passed") is not True:
            raise ValueError(
                "Validation evidence with passed=true is required."
            )

    initialise_registry()
    with _connect() as conn:
        cursor = conn.execute("""
            UPDATE kitt_strategy_versions
            SET status = ?, validation_json = ?
            WHERE strategy_name = ? AND version = ?
        """, (
            status,
            json.dumps(validation or {}),
            strategy_name,
            version,
        ))
        if cursor.rowcount == 0:
            raise ValueError("Strategy version not found.")

    return get_strategy(strategy_name, version)


def get_strategy(strategy_name: str, version: str):
    initialise_registry()
    with _connect() as conn:
        row = conn.execute("""
            SELECT * FROM kitt_strategy_versions
            WHERE strategy_name = ? AND version = ?
        """, (strategy_name, version)).fetchone()

    if not row:
        return None

    result = dict(row)
    result["definition"] = json.loads(result.pop("definition_json"))
    result["validation"] = json.loads(result.pop("validation_json") or "{}")
    return result


def list_strategies(strategy_name: str | None = None):
    initialise_registry()
    with _connect() as conn:
        if strategy_name:
            rows = conn.execute("""
                SELECT strategy_name, version, fingerprint, status,
                       created_at, validation_json
                FROM kitt_strategy_versions
                WHERE strategy_name = ?
                ORDER BY created_at DESC
            """, (strategy_name,)).fetchall()
        else:
            rows = conn.execute("""
                SELECT strategy_name, version, fingerprint, status,
                       created_at, validation_json
                FROM kitt_strategy_versions
                ORDER BY created_at DESC
            """).fetchall()

    results = []
    for row in rows:
        item = dict(row)
        item["validation"] = json.loads(item.pop("validation_json") or "{}")
        results.append(item)
    return results

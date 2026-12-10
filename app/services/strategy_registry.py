from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from app.db.database import get_connection
from app.services.research_audit import append_research_audit_event


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _fingerprint(definition: dict) -> str:
    return hashlib.sha256(_canonical(definition).encode("utf-8")).hexdigest()


def initialise_registry():
    with get_connection() as conn:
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
                definition_sha256 TEXT,
                UNIQUE(strategy_name, version)
            )
        """)
        columns = {row["name"] for row in conn.execute(
            "PRAGMA table_info(kitt_strategy_versions)"
        ).fetchall()}
        if "definition_sha256" not in columns:
            conn.execute(
                "ALTER TABLE kitt_strategy_versions ADD COLUMN definition_sha256 TEXT"
            )


def register_strategy(
    strategy_name: str,
    version: str,
    definition: dict[str, Any],
):
    if not isinstance(strategy_name, str) or not strategy_name.strip():
        raise ValueError("Strategy name is required.")
    if not isinstance(version, str) or not version.strip():
        raise ValueError("Strategy version is required.")
    if not isinstance(definition, dict) or not definition:
        raise ValueError("A non-empty strategy definition is required.")

    initialise_registry()
    canonical_definition = _canonical(definition)
    fingerprint = _fingerprint(definition)
    now = datetime.now(timezone.utc).isoformat()

    with get_connection() as conn:
        existing = conn.execute("""
            SELECT fingerprint FROM kitt_strategy_versions
            WHERE strategy_name = ? AND version = ?
        """, (strategy_name.strip(), version.strip())).fetchone()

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
                status, created_at, definition_sha256
            ) VALUES (?, ?, ?, ?, 'draft', ?, ?)
        """, (
            strategy_name.strip(), version.strip(), fingerprint,
            canonical_definition, now, fingerprint,
        ))

    append_research_audit_event(
        "strategy_version", f"{strategy_name.strip()}:{version.strip()}",
        "registered", {"fingerprint": fingerprint, "status": "draft"},
    )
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
    if validation is not None and not isinstance(validation, dict):
        raise ValueError("Validation evidence must be an object.")
    if status == "validated":
        if not validation or validation.get("passed") is not True:
            raise ValueError("Validation evidence with passed=true is required.")

    initialise_registry()
    with get_connection() as conn:
        row = conn.execute("""
            SELECT status FROM kitt_strategy_versions
            WHERE strategy_name = ? AND version = ?
        """, (strategy_name, version)).fetchone()
        if row is None:
            raise ValueError("Strategy version not found.")

        previous_status = row["status"]
        transitions = {
            "draft": {"draft", "validated", "retired"},
            "validated": {"validated", "retired"},
            "retired": {"retired"},
        }
        if status not in transitions.get(previous_status, set()):
            raise ValueError(
                f"Invalid strategy lifecycle transition: {previous_status} -> {status}."
            )
        conn.execute("""
            UPDATE kitt_strategy_versions
            SET status = ?, validation_json = ?
            WHERE strategy_name = ? AND version = ?
        """, (
            status, _canonical(validation or {}), strategy_name, version,
        ))

    if status != previous_status or validation is not None:
        append_research_audit_event(
            "strategy_version", f"{strategy_name}:{version}", "status_changed",
            {"previous_status": previous_status, "status": status,
             "validation": validation or {}},
        )
    return get_strategy(strategy_name, version)


def get_strategy(strategy_name: str, version: str):
    initialise_registry()
    with get_connection() as conn:
        row = conn.execute("""
            SELECT * FROM kitt_strategy_versions
            WHERE strategy_name = ? AND version = ?
        """, (strategy_name, version)).fetchone()

    if not row:
        return None

    result = dict(row)
    definition = json.loads(result.pop("definition_json"))
    validation = json.loads(result.pop("validation_json") or "{}")
    fingerprint = _fingerprint(definition)
    if fingerprint != result["fingerprint"]:
        raise ValueError("Stored strategy definition integrity verification failed.")
    if result.get("definition_sha256") and result["definition_sha256"] != fingerprint:
        raise ValueError("Stored strategy definition hash verification failed.")
    result["definition"] = definition
    result["validation"] = validation
    result["integrity"] = {
        "status": "verified" if result.get("definition_sha256") else "legacy_unverified",
        "definition_sha256": result.get("definition_sha256"),
    }
    return result


def list_strategies(strategy_name: str | None = None):
    initialise_registry()
    with get_connection() as conn:
        if strategy_name:
            rows = conn.execute("""
                SELECT strategy_name, version, fingerprint, status,
                       created_at, validation_json, definition_sha256
                FROM kitt_strategy_versions
                WHERE strategy_name = ?
                ORDER BY created_at DESC, id DESC
            """, (strategy_name,)).fetchall()
        else:
            rows = conn.execute("""
                SELECT strategy_name, version, fingerprint, status,
                       created_at, validation_json, definition_sha256
                FROM kitt_strategy_versions
                ORDER BY created_at DESC, id DESC
            """).fetchall()

    results = []
    for row in rows:
        item = dict(row)
        item["validation"] = json.loads(item.pop("validation_json") or "{}")
        item["integrity"] = {
            "status": "verified" if item.get("definition_sha256") else "legacy_unverified",
            "definition_sha256": item.get("definition_sha256"),
        }
        results.append(item)
    return results

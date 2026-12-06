from __future__ import annotations

import hashlib
import hmac
import json
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any

from app.db.database import get_connection
from app.services.research_jobs import initialize_research_jobs_schema

ARTIFACT_SCHEMA_VERSION = 1
MAX_ARTIFACT_BYTES = 262144
PHASE_DEPENDENCIES = {
    "market_data": (),
    "data_quality": ("market_data",),
    "market_analysis": ("market_data", "data_quality"),
    "multi_timeframe": ("market_data",),
    "feed_status": ("market_data",),
    "dataset_summary": ("market_data",),
    "evidence_assessment": ("data_quality", "multi_timeframe"),
    "finalize": (
        "market_data", "data_quality", "market_analysis", "multi_timeframe",
        "feed_status", "dataset_summary", "evidence_assessment",
    ),
}


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _artifact_hash(
    job_id: str, phase: str, attempt_number: int, job_fingerprint: str,
    payload: dict, dependency_hashes: dict[str, str],
) -> str:
    envelope = {
        "schema_version": ARTIFACT_SCHEMA_VERSION,
        "job_id": job_id,
        "phase": phase,
        "attempt_number": attempt_number,
        "job_fingerprint": job_fingerprint,
        "dependency_hashes": dependency_hashes,
        "payload": payload,
    }
    return _digest(_canonical(envelope))


def initialize_phase_artifacts_schema() -> None:
    initialize_research_jobs_schema()
    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS research_job_phase_artifacts (
                artifact_id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                phase TEXT NOT NULL,
                schema_version INTEGER NOT NULL,
                attempt_number INTEGER NOT NULL,
                worker_id TEXT,
                job_fingerprint TEXT NOT NULL,
                dependency_hashes_json TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                payload_hash TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(job_id, phase, attempt_number),
                FOREIGN KEY(job_id) REFERENCES research_jobs(job_id)
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_research_phase_artifacts_job
            ON research_job_phase_artifacts(job_id, phase, attempt_number DESC)
        """)


def _job_fingerprint(job: dict) -> str:
    identity = {
        "symbol": str(job["symbol"]).upper(),
        "timeframe": str(job["timeframe"]).upper(),
        "candle_limit": int(job["candle_limit"]),
    }
    return _digest(_canonical(identity))


def _verified_row(row: sqlite3.Row, job: dict) -> tuple[bool, str, dict | None]:
    if row["schema_version"] != ARTIFACT_SCHEMA_VERSION:
        return False, "unsupported_schema", None
    if not hmac.compare_digest(str(row["job_fingerprint"]), _job_fingerprint(job)):
        return False, "job_parameters_mismatch", None
    try:
        payload = json.loads(row["payload_json"])
        dependencies = json.loads(row["dependency_hashes_json"])
    except (TypeError, json.JSONDecodeError):
        return False, "malformed_artifact", None
    if not isinstance(payload, dict) or not isinstance(dependencies, dict):
        return False, "invalid_artifact_shape", None
    if len(row["payload_json"].encode("utf-8")) > MAX_ARTIFACT_BYTES:
        return False, "artifact_too_large", None
    if set(dependencies) != set(PHASE_DEPENDENCIES.get(row["phase"], ())):
        return False, "dependency_contract_mismatch", None
    if any(
        not isinstance(key, str) or not isinstance(value, str)
        or re.fullmatch(r"[0-9a-f]{64}", value) is None
        for key, value in dependencies.items()
    ):
        return False, "invalid_dependency_hashes", None
    if row["phase"] not in PHASE_DEPENDENCIES:
        return False, "unknown_phase", None
    try:
        actual = _artifact_hash(
            row["job_id"], row["phase"], row["attempt_number"],
            row["job_fingerprint"], payload, dependencies,
        )
    except (TypeError, ValueError, OverflowError):
        return False, "malformed_artifact", None
    if not hmac.compare_digest(str(row["payload_hash"]), actual):
        return False, "integrity_mismatch", None
    return True, "verified", {
        "artifact_id": row["artifact_id"],
        "job_id": row["job_id"],
        "phase": row["phase"],
        "schema_version": row["schema_version"],
        "attempt_number": row["attempt_number"],
        "worker_id": row["worker_id"],
        "job_fingerprint": row["job_fingerprint"],
        "dependency_hashes": dependencies,
        "payload_hash": row["payload_hash"],
        "created_at": row["created_at"],
        "payload": payload,
    }


def save_research_phase_artifact(
    job_id: str,
    lease_token: str,
    phase: str,
    payload: dict,
    dependency_hashes: dict[str, str] | None = None,
    worker_id: str | None = None,
) -> dict:
    if phase not in PHASE_DEPENDENCIES:
        raise ValueError("Unsupported research phase.")
    if not isinstance(payload, dict):
        raise ValueError("Artifact payload must be an object.")
    if dependency_hashes is None:
        dependency_hashes = {}
    if not isinstance(dependency_hashes, dict):
        raise ValueError("dependency_hashes must be an object.")
    required = set(PHASE_DEPENDENCIES[phase])
    if set(dependency_hashes) != required or any(
        not isinstance(key, str) or not isinstance(value, str) or len(value) != 64
        for key, value in dependency_hashes.items()
    ):
        raise ValueError("Artifact dependency hashes do not match the phase contract.")
    payload_json = _canonical(payload)
    if len(payload_json.encode("utf-8")) > MAX_ARTIFACT_BYTES:
        raise ValueError("Artifact exceeds the 256 KB storage limit.")
    initialize_phase_artifacts_schema()
    now = datetime.now(timezone.utc)
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        job = connection.execute(
            "SELECT * FROM research_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
        if job is None:
            raise LookupError("Research job not found.")
        if (
            job["status"] != "running"
            or not lease_token
            or not hmac.compare_digest(str(job["lease_token"] or ""), str(lease_token))
            or not job["lease_expires_at"]
            or datetime.fromisoformat(job["lease_expires_at"]) <= now
            or (worker_id is not None and job["worker_id"] != worker_id)
        ):
            raise ValueError("Research job lease is no longer valid.")
        attempt = int(job["attempts"])
        for dependency in PHASE_DEPENDENCIES[phase]:
            dependency_row = connection.execute(
                """SELECT * FROM research_job_phase_artifacts
                   WHERE job_id = ? AND phase = ?
                   ORDER BY attempt_number DESC, artifact_id DESC LIMIT 1""",
                (job_id, dependency),
            ).fetchone()
            if dependency_row is None:
                raise ValueError(f"Required dependency artifact is missing: {dependency}.")
            dependency_valid, dependency_reason, dependency_artifact = _verified_row(
                dependency_row, dict(job)
            )
            if not dependency_valid or dependency_artifact is None:
                raise ValueError(
                    f"Required dependency artifact is not verified: {dependency} ({dependency_reason})."
                )
            if not hmac.compare_digest(
                dependency_hashes[dependency], dependency_artifact["payload_hash"]
            ):
                raise ValueError(f"Dependency hash mismatch for phase: {dependency}.")
        existing = connection.execute(
            """SELECT artifact_id FROM research_job_phase_artifacts
               WHERE job_id = ? AND phase = ? AND attempt_number = ?""",
            (job_id, phase, attempt),
        ).fetchone()
        if existing:
            raise ValueError("A phase artifact is immutable once stored for an attempt.")
        fingerprint = _job_fingerprint(dict(job))
        content_hash = _artifact_hash(
            job_id, phase, attempt, fingerprint, payload, dependency_hashes
        )
        cursor = connection.execute(
            """INSERT INTO research_job_phase_artifacts (
                job_id, phase, schema_version, attempt_number, worker_id,
                job_fingerprint, dependency_hashes_json, payload_json,
                payload_hash, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                job_id, phase, ARTIFACT_SCHEMA_VERSION, attempt, worker_id,
                fingerprint, _canonical(dependency_hashes),
                payload_json, content_hash, now.isoformat(),
            ),
        )
        return {
            "artifact_id": cursor.lastrowid,
            "job_id": job_id,
            "phase": phase,
            "attempt_number": attempt,
            "payload_hash": content_hash,
            "stored": True,
            "immutable": True,
        }


def load_reusable_research_phase_artifact(
    job_id: str,
    lease_token: str,
    phase: str,
    current_attempt: int,
    dependency_hashes: dict[str, str] | None = None,
    worker_id: str | None = None,
) -> dict | None:
    if phase not in PHASE_DEPENDENCIES:
        raise ValueError("Unsupported research phase.")
    if isinstance(current_attempt, bool) or not isinstance(current_attempt, int) or current_attempt < 1:
        raise ValueError("current_attempt must be a positive integer.")
    expected = dependency_hashes or {}
    required = set(PHASE_DEPENDENCIES[phase])
    if not isinstance(expected, dict) or set(expected) != required:
        raise ValueError("Artifact dependency hashes do not match the phase contract.")
    if any(not isinstance(key, str) or not isinstance(value, str) or len(value) != 64
           for key, value in expected.items()):
        raise ValueError("Artifact dependency hashes are invalid.")
    initialize_phase_artifacts_schema()
    now = datetime.now(timezone.utc)
    with get_connection() as connection:
        job_row = connection.execute(
            "SELECT * FROM research_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
        if job_row is None:
            raise LookupError("Research job not found.")
        job = dict(job_row)
        if (
            job["status"] != "running"
            or not lease_token
            or not hmac.compare_digest(str(job["lease_token"] or ""), str(lease_token))
            or not job["lease_expires_at"]
            or datetime.fromisoformat(job["lease_expires_at"]) <= now
            or (worker_id is not None and job["worker_id"] != worker_id)
            or int(job["attempts"]) != current_attempt
        ):
            raise ValueError("Research job lease or attempt is no longer valid.")
        rows = connection.execute(
            """SELECT * FROM research_job_phase_artifacts
               WHERE job_id = ? AND phase = ? AND attempt_number < ?
               ORDER BY attempt_number DESC, artifact_id DESC""",
            (job_id, phase, current_attempt),
        ).fetchall()
    for row in rows:
        valid, _, artifact = _verified_row(row, job)
        if not valid or artifact is None:
            continue
        stored_dependencies = artifact["dependency_hashes"]
        if set(stored_dependencies) != required:
            continue
        if any(
            not hmac.compare_digest(
                str(stored_dependencies.get(dependency, "")),
                expected[dependency],
            )
            for dependency in required
        ):
            continue
        return {
            "job_id": job_id,
            "phase": phase,
            "attempt_number": artifact["attempt_number"],
            "payload_hash": artifact["payload_hash"],
            "payload": artifact["payload"],
            "verified": True,
            "reusable": True,
        }
    return None


def list_research_phase_artifacts(job_id: str, include_payload: bool = False) -> dict | None:
    initialize_phase_artifacts_schema()
    with get_connection() as connection:
        job_row = connection.execute(
            "SELECT * FROM research_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
        if job_row is None:
            return None
        rows = connection.execute(
            """SELECT * FROM research_job_phase_artifacts
               WHERE job_id = ? ORDER BY attempt_number DESC, artifact_id DESC""",
            (job_id,),
        ).fetchall()
    job = dict(job_row)
    items = []
    for row in rows:
        valid, reason, artifact = _verified_row(row, job)
        if artifact is None:
            artifact = {
                "artifact_id": row["artifact_id"], "job_id": job_id,
                "phase": row["phase"], "attempt_number": row["attempt_number"],
                "payload_hash": row["payload_hash"],
            }
        artifact["verified"] = valid
        artifact["verification_reason"] = reason
        if not include_payload:
            artifact.pop("payload", None)
        items.append(artifact)
    return {"job_id": job_id, "total": len(items), "items": items}



def audit_research_phase_artifact_lineage(job_id: str) -> dict | None:
    """Verify artifact integrity and that every dependency resolves upstream.

    This is an audit only. It never grants a worker lease or authorizes reuse.
    """
    initialize_phase_artifacts_schema()
    with get_connection() as connection:
        job_row = connection.execute(
            "SELECT * FROM research_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
        if job_row is None:
            return None
        job = dict(job_row)
        rows = connection.execute(
            """SELECT * FROM research_job_phase_artifacts
               WHERE job_id = ? ORDER BY artifact_id ASC""",
            (job_id,),
        ).fetchall()

    verified_by_phase: dict[str, list[dict]] = {}
    items = []
    verified_count = 0

    for row in rows:
        valid, reason, artifact = _verified_row(row, job)
        errors: list[str] = []
        phase = str(row["phase"])

        if not valid or artifact is None:
            errors.append(f"artifact_unverified:{reason}")
        else:
            verified_count += 1
            for dependency in PHASE_DEPENDENCIES[phase]:
                dependency_hash = artifact["dependency_hashes"].get(dependency)
                matches = [
                    candidate
                    for candidate in verified_by_phase.get(dependency, [])
                    if hmac.compare_digest(
                        str(candidate["payload_hash"]),
                        str(dependency_hash or ""),
                    )
                ]
                if not matches:
                    errors.append(f"unresolved_dependency:{dependency}")
                    continue
                if not any(
                    int(candidate["artifact_id"]) < int(row["artifact_id"])
                    for candidate in matches
                ):
                    errors.append(f"dependency_order_violation:{dependency}")

            verified_by_phase.setdefault(phase, []).append({
                "artifact_id": row["artifact_id"],
                "payload_hash": artifact["payload_hash"],
            })

        items.append({
            "artifact_id": row["artifact_id"],
            "job_id": job_id,
            "phase": phase,
            "attempt_number": row["attempt_number"],
            "payload_hash": row["payload_hash"],
            "verified": bool(valid),
            "verification_reason": reason,
            "lineage_errors": errors,
            "lineage_healthy": not errors,
        })

    lineage_healthy = all(item["lineage_healthy"] for item in items)
    return {
        "job_id": job_id,
        "lineage_healthy": lineage_healthy,
        "total": len(items),
        "verified": verified_count,
        "invalid": len(items) - verified_count,
        "items": items,
    }


def get_research_phase_recovery_plan(job_id: str) -> dict | None:
    """Return an advisory recovery inventory without authorizing artifact reuse.

    Reuse is decided only by load_reusable_research_phase_artifact(), which
    requires the current worker lease, attempt and exact dependency hashes.
    """
    initialize_phase_artifacts_schema()
    with get_connection() as connection:
        job_row = connection.execute(
            "SELECT * FROM research_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
    if job_row is None:
        return None

    job = dict(job_row)
    listing = list_research_phase_artifacts(job_id, include_payload=False)
    lineage = audit_research_phase_artifact_lineage(job_id)
    lineage_items = {
        item["artifact_id"]: item
        for item in (lineage or {}).get("items", [])
    }

    latest_by_phase: dict[str, dict] = {}
    for item in (listing or {}).get("items", []):
        phase = item["phase"]
        if phase not in latest_by_phase:
            latest_by_phase[phase] = item

    phases = {}
    for phase in PHASE_DEPENDENCIES:
        artifact = latest_by_phase.get(phase)
        lineage_item = lineage_items.get(
            artifact.get("artifact_id") if artifact else None
        )
        lineage_errors = (
            lineage_item.get("lineage_errors", [])
            if lineage_item else []
        )
        artifact_verified = bool(artifact and artifact.get("verified"))
        lineage_valid = bool(lineage_item and lineage_item.get("lineage_healthy"))
        available = artifact_verified and lineage_valid

        if available:
            reason = "requires_active_lease_and_dependency_match"
        elif artifact and not artifact_verified:
            reason = artifact.get("verification_reason", "artifact_unverified")
        elif artifact and lineage_errors:
            reason = "broken_lineage"
        else:
            reason = "artifact_unavailable"

        phases[phase] = {
            "artifact_available": available,
            "reusable": False,
            "reason": reason,
            "artifact_id": artifact.get("artifact_id") if artifact else None,
            "attempt_number": artifact.get("attempt_number") if artifact else None,
            "payload_hash": artifact.get("payload_hash") if artifact else None,
            "lineage_errors": lineage_errors,
        }

    return {
        "job_id": job_id,
        "job_status": job.get("status"),
        "current_attempt": int(job.get("attempts") or 0),
        "lineage_healthy": bool((lineage or {}).get("lineage_healthy")),
        "resume_enabled": False,
        "resume_reason": "requires_active_worker_lease_and_exact_dependency_validation",
        "phases": phases,
    }

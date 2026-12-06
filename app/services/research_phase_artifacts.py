from __future__ import annotations

import hashlib
import hmac
import json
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
    actual = _artifact_hash(
        row["job_id"], row["phase"], row["attempt_number"],
        row["job_fingerprint"], payload, dependencies,
    )
    if not hmac.compare_digest(str(row["payload_hash"]), actual):
        return False, "integrity_mismatch", None
    if row["phase"] not in PHASE_DEPENDENCIES:
        return False, "unknown_phase", None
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
    """Verify that every recorded dependency points to a verified upstream artifact."""
    initialize_phase_artifacts_schema()
    with get_connection() as connection:
        job_row = connection.execute(
            "SELECT * FROM research_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
        if job_row is None:
            return None
        rows = connection.execute(
            """SELECT * FROM research_job_phase_artifacts
               WHERE job_id = ?
               ORDER BY attempt_number ASC, artifact_id ASC""",
            (job_id,),
        ).fetchall()

    job = dict(job_row)
    verified_by_hash: dict[str, tuple[str, int]] = {}
    audited = []
    for row in rows:
        valid, reason, artifact = _verified_row(row, job)
        lineage_errors = []
        if valid and artifact is not None:
            expected_dependencies = set(PHASE_DEPENDENCIES[artifact["phase"]])
            actual_dependencies = set(artifact["dependency_hashes"])
            if actual_dependencies != expected_dependencies:
                lineage_errors.append("dependency_contract_mismatch")
            else:
                for dependency in PHASE_DEPENDENCIES[artifact["phase"]]:
                    reference = verified_by_hash.get(artifact["dependency_hashes"][dependency])
                    if reference is None or reference[0] != dependency:
                        lineage_errors.append(f"unresolved_dependency:{dependency}")
                    elif reference[1] > artifact["attempt_number"]:
                        lineage_errors.append(f"future_dependency:{dependency}")
            if not lineage_errors:
                verified_by_hash[artifact["payload_hash"]] = (
                    artifact["phase"], artifact["attempt_number"]
                )
        audited.append({
            "artifact_id": row["artifact_id"],
            "phase": row["phase"],
            "attempt_number": row["attempt_number"],
            "payload_hash": row["payload_hash"],
            "integrity_verified": valid,
            "integrity_reason": reason,
            "lineage_verified": bool(valid and not lineage_errors),
            "lineage_errors": lineage_errors,
        })

    invalid = [item for item in audited if not item["lineage_verified"]]
    return {
        "job_id": job_id,
        "total": len(audited),
        "verified": len(audited) - len(invalid),
        "invalid": len(invalid),
        "lineage_healthy": not invalid,
        "items": audited,
        "research_only": True,
        "broker_orders_enabled": False,
    }


def get_research_phase_recovery_plan(job_id: str) -> dict | None:
    listing = list_research_phase_artifacts(job_id, include_payload=False)
    if listing is None:
        return None
    lineage = audit_research_phase_artifact_lineage(job_id)
    lineage_hashes = {item["payload_hash"] for item in lineage["items"] if item["lineage_verified"]} if lineage else set()
    latest: dict[str, dict] = {}
    for item in listing["items"]:
        if item["phase"] not in latest and item["verified"] and item["payload_hash"] in lineage_hashes:
            latest[item["phase"]] = item
    phases = {}
    for phase, dependencies in PHASE_DEPENDENCIES.items():
        artifact = latest.get(phase)
        missing = [dependency for dependency in dependencies if dependency not in latest]
        phases[phase] = {
            "artifact_available": artifact is not None,
            "artifact_hash": artifact.get("payload_hash") if artifact else None,
            "artifact_attempt": artifact.get("attempt_number") if artifact else None,
            "dependencies_available": not missing,
            "missing_dependencies": missing,
            "reusable": False,
            "reason": (
                "requires_active_lease_and_dependency_match" if artifact and not missing
                else "artifact_missing_or_lineage_invalid" if not artifact
                else "dependency_artifact_missing"
            ),
        }
    return {
        "job_id": job_id,
        "artifact_schema_version": ARTIFACT_SCHEMA_VERSION,
        "artifact_count": listing["total"],
        "lineage_healthy": bool(lineage and lineage["lineage_healthy"]),
        "lineage_invalid_count": lineage["invalid"] if lineage else 0,
        "phases": phases,
        "resume_enabled": False,
        "policy": "verified_phase_reuse_with_replay_fallback",
        "reason": "requires_active_worker_lease_and_dependency_match",
        "research_only": True,
        "broker_orders_enabled": False,
    }

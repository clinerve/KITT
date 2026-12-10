from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from app.db.database import get_connection

JOB_STATUSES = {"queued", "running", "retry_wait", "completed", "failed", "cancelled"}


class ResearchJobCancelled(Exception):
    """Raised at safe research phase boundaries after cancellation."""

SUPPORTED_SYMBOLS = {"EURUSD", "XAUUSD"}
SUPPORTED_TIMEFRAMES = {"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"}
CHECKPOINT_SCHEMA_VERSION = 1
RESEARCH_PHASES = (
    "market_data", "data_quality", "market_analysis", "multi_timeframe",
    "feed_status", "dataset_summary", "evidence_assessment", "finalize",
)
LEGACY_PHASE_ALIASES = {"data_validation": "data_quality"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None = None) -> str:
    return (value or _now()).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def initialize_research_jobs_schema() -> None:
    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS research_jobs (
                job_id TEXT PRIMARY KEY,
                idempotency_key TEXT UNIQUE,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                candle_limit INTEGER NOT NULL,
                status TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                max_attempts INTEGER NOT NULL DEFAULT 3,
                available_at TEXT NOT NULL,
                lease_token TEXT,
                lease_expires_at TEXT,
                worker_id TEXT,
                recovery_count INTEGER NOT NULL DEFAULT 0,
                cancel_requested INTEGER NOT NULL DEFAULT 0,
                cancel_requested_at TEXT,
                checkpoint_json TEXT NOT NULL DEFAULT '{}',
                result_json TEXT,
                error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                started_at TEXT,
                completed_at TEXT
            )
        """)
        columns = {row[1] for row in connection.execute("PRAGMA table_info(research_jobs)").fetchall()}
        if "worker_id" not in columns:
            connection.execute("ALTER TABLE research_jobs ADD COLUMN worker_id TEXT")
        if "recovery_count" not in columns:
            connection.execute("ALTER TABLE research_jobs ADD COLUMN recovery_count INTEGER NOT NULL DEFAULT 0")
        if "cancel_requested_at" not in columns:
            connection.execute("ALTER TABLE research_jobs ADD COLUMN cancel_requested_at TEXT")
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_research_jobs_worker
            ON research_jobs(worker_id, status, lease_expires_at)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_research_jobs_queue_v2
            ON research_jobs(status, available_at, created_at, job_id)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_research_jobs_status
            ON research_jobs(status, updated_at DESC)
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS research_job_recoveries (
                recovery_id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                attempt_number INTEGER NOT NULL,
                recovery_number INTEGER NOT NULL,
                previous_worker_id TEXT,
                previous_lease_expires_at TEXT,
                outcome TEXT NOT NULL,
                recovered_at TEXT NOT NULL,
                FOREIGN KEY(job_id) REFERENCES research_jobs(job_id)
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_research_job_recoveries_job
            ON research_job_recoveries(job_id, recovery_number)
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS research_job_checkpoint_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                attempt_number INTEGER NOT NULL DEFAULT 0,
                worker_id TEXT,
                event_type TEXT NOT NULL,
                reason TEXT,
                checkpoint_sequence INTEGER,
                created_at TEXT NOT NULL,
                FOREIGN KEY(job_id) REFERENCES research_jobs(job_id)
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_research_job_checkpoint_events
            ON research_job_checkpoint_events(job_id, event_id DESC)
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS research_job_attempts (
                attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                attempt_number INTEGER NOT NULL,
                status TEXT NOT NULL,
                lease_token TEXT,
                worker_id TEXT,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                error TEXT,
                checkpoint_json TEXT NOT NULL DEFAULT '{}',
                UNIQUE(job_id, attempt_number),
                FOREIGN KEY(job_id) REFERENCES research_jobs(job_id)
            )
        """)
        attempt_columns = {row[1] for row in connection.execute("PRAGMA table_info(research_job_attempts)").fetchall()}
        if "worker_id" not in attempt_columns:
            connection.execute("ALTER TABLE research_job_attempts ADD COLUMN worker_id TEXT")
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_research_job_attempts_job
            ON research_job_attempts(job_id, attempt_number)
        """)


def _validate(symbol: str, timeframe: str, candle_limit: int) -> tuple[str, str, int]:
    if not isinstance(symbol, str) or not isinstance(timeframe, str):
        raise ValueError("Symbol and timeframe must be strings.")
    symbol, timeframe = symbol.strip().upper(), timeframe.strip().upper()
    if symbol not in SUPPORTED_SYMBOLS:
        raise ValueError("Unsupported research instrument.")
    if timeframe not in SUPPORTED_TIMEFRAMES:
        raise ValueError("Unsupported research timeframe.")
    if isinstance(candle_limit, bool) or not isinstance(candle_limit, int) or not 30 <= candle_limit <= 2000:
        raise ValueError("candle_limit must be an integer between 30 and 2000.")
    return symbol, timeframe, candle_limit


def _decode_checkpoint(raw: str | None) -> dict:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return {"_malformed_checkpoint": True}
    return value if isinstance(value, dict) else {"_malformed_checkpoint": True}


def _checkpoint_fingerprint(job: dict) -> str:
    identity = {"symbol": str(job["symbol"]).upper(),
                "timeframe": str(job["timeframe"]).upper(),
                "candle_limit": int(job["candle_limit"])}
    return hashlib.sha256(_json(identity).encode("utf-8")).hexdigest()


def _validate_checkpoint(checkpoint: dict, job: dict) -> tuple[bool, str]:
    if not checkpoint:
        return False, "empty"
    if not isinstance(checkpoint, dict) or isinstance(checkpoint.get("schema_version"), bool) or checkpoint.get("schema_version") != CHECKPOINT_SCHEMA_VERSION:
        return False, "unsupported_or_legacy_schema"
    checksum = checkpoint.get("checksum")
    body = {key: value for key, value in checkpoint.items() if key != "checksum"}
    expected = hashlib.sha256(_json(body).encode("utf-8")).hexdigest()
    if not isinstance(checksum, str) or not hmac.compare_digest(checksum, expected):
        return False, "integrity_mismatch"
    if checkpoint.get("job_fingerprint") != _checkpoint_fingerprint(job):
        return False, "job_parameters_mismatch"
    sequence = checkpoint.get("sequence")
    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1:
        return False, "invalid_sequence"
    attempt_number = checkpoint.get("attempt_number", 0)
    if isinstance(attempt_number, bool) or not isinstance(attempt_number, int) or attempt_number < 0:
        return False, "invalid_attempt_number"
    phase = checkpoint.get("phase")
    if phase not in RESEARCH_PHASES:
        return False, "unknown_phase"
    completed = checkpoint.get("completed_phases", [])
    if not isinstance(completed, list) or any(item not in RESEARCH_PHASES for item in completed):
        return False, "invalid_completed_phases"
    indexes = [RESEARCH_PHASES.index(item) for item in completed]
    if indexes != sorted(set(indexes)) or any(index > RESEARCH_PHASES.index(phase) for index in indexes):
        return False, "non_monotonic_completed_phases"
    if not isinstance(checkpoint.get("details", {}), dict):
        return False, "invalid_details"
    if not isinstance(checkpoint.get("completed", False), bool):
        return False, "invalid_completion_flag"
    if len(_json(checkpoint).encode("utf-8")) > 65536:
        return False, "checkpoint_too_large"
    return True, "verified"


def _seal_checkpoint(job: dict, payload: dict, sequence: int, attempt_number: int) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("checkpoint must be an object.")
    raw_phase = payload.get("phase")
    if not isinstance(raw_phase, str):
        raise ValueError("checkpoint phase must be a supported research phase.")
    phase = LEGACY_PHASE_ALIASES.get(raw_phase, raw_phase)
    if phase not in RESEARCH_PHASES:
        raise ValueError("checkpoint phase is not a supported research phase.")
    completed = payload.get("completed_phases", [])
    if not isinstance(completed, list) or any(item not in RESEARCH_PHASES for item in completed):
        raise ValueError("checkpoint completed_phases contains an unsupported phase.")
    indexes = [RESEARCH_PHASES.index(item) for item in completed]
    if indexes != sorted(set(indexes)) or any(index > RESEARCH_PHASES.index(phase) for index in indexes):
        raise ValueError("checkpoint completed_phases must be unique and ordered.")
    details = {key: value for key, value in payload.items()
               if key not in {"phase", "completed_phases", "completed"}}
    body = {"schema_version": CHECKPOINT_SCHEMA_VERSION,
            "job_fingerprint": _checkpoint_fingerprint(job),
            "sequence": sequence, "attempt_number": attempt_number, "phase": phase,
            "completed_phases": completed,
            "completed": bool(payload.get("completed", False)),
            "details": details}
    if len(_json(body).encode("utf-8")) > 65536:
        raise ValueError("checkpoint exceeds the 64 KB storage limit.")
    body["checksum"] = hashlib.sha256(_json(body).encode("utf-8")).hexdigest()
    return body


def _row(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    item = dict(row)
    for key in ("checkpoint_json", "result_json"):
        raw = item.pop(key, None)
        if key == "checkpoint_json":
            item["checkpoint"] = _decode_checkpoint(raw)
        else:
            item["result"] = json.loads(raw) if raw else None
    item["cancel_requested"] = bool(item["cancel_requested"])
    valid, status = _validate_checkpoint(item["checkpoint"], item)
    item["checkpoint_status"] = status
    item["checkpoint_version"] = item["checkpoint"].get("schema_version") if valid else None
    item["checkpoint_sequence"] = item["checkpoint"].get("sequence") if valid else None
    item["checkpoint_attempt_number"] = item["checkpoint"].get("attempt_number") if valid else None
    item["checkpoint_recovery"] = {
        "verified": valid,
        "policy": "replay_from_start",
        "resumable": False,
        "reason": ("phase_outputs_not_persisted" if valid else status),
    }
    if not valid:
        item["checkpoint"] = {}
    return item


def create_research_job(symbol: str, timeframe: str = "H1", candle_limit: int = 300,
                        idempotency_key: str | None = None, max_attempts: int = 3) -> dict:
    symbol, timeframe, candle_limit = _validate(symbol, timeframe, candle_limit)
    if idempotency_key is not None:
        if not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key) > 160:
            raise ValueError("idempotency_key must contain 1 to 160 characters.")
        idempotency_key = idempotency_key.strip()
    if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or not 1 <= max_attempts <= 5:
        raise ValueError("max_attempts must be between 1 and 5.")
    initialize_research_jobs_schema()
    now = _iso()
    job_id = str(uuid.uuid4())
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        if idempotency_key:
            existing = connection.execute(
                "SELECT * FROM research_jobs WHERE idempotency_key = ?", (idempotency_key,)
            ).fetchone()
            if existing:
                if (existing["symbol"], existing["timeframe"], existing["candle_limit"]) != (symbol, timeframe, candle_limit):
                    raise ValueError("Idempotency key was already used with a different job request.")
                result = _row(existing)
                result["deduplicated"] = True
                return result
        connection.execute("""
            INSERT INTO research_jobs (
                job_id, idempotency_key, symbol, timeframe, candle_limit, status,
                max_attempts, available_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?)
        """, (job_id, idempotency_key, symbol, timeframe, candle_limit, max_attempts, now, now, now))
        row = connection.execute("SELECT * FROM research_jobs WHERE job_id = ?", (job_id,)).fetchone()
    result = _row(row)
    result["deduplicated"] = False
    return result


def get_research_job(job_id: str) -> dict | None:
    initialize_research_jobs_schema()
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM research_jobs WHERE job_id = ?", (job_id,)).fetchone()
        attempts = connection.execute("""
            SELECT attempt_number, status, worker_id, started_at, finished_at, error, checkpoint_json
            FROM research_job_attempts WHERE job_id = ? ORDER BY attempt_number
        """, (job_id,)).fetchall()
    result = _row(row)
    if result is not None:
        result["attempt_history"] = []
        for attempt in attempts:
            item = dict(attempt)
            checkpoint = _decode_checkpoint(item.pop("checkpoint_json", None))
            valid, status = _validate_checkpoint(checkpoint, dict(row))
            item["checkpoint_status"] = status
            item["checkpoint"] = checkpoint if valid else {}
            result["attempt_history"].append(item)
    return result


def list_research_jobs(status: str | None = None, limit: int = 50) -> list[dict]:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200.")
    if status is not None and status not in JOB_STATUSES:
        raise ValueError("Unsupported research job status.")
    initialize_research_jobs_schema()
    with get_connection() as connection:
        if status:
            rows = connection.execute(
                "SELECT * FROM research_jobs WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                (status, limit),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM research_jobs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
    return [_row(row) for row in rows]


def claim_research_job(job_id: str | None = None, lease_seconds: int = 900, worker_id: str | None = None, max_active_jobs: int | None = None) -> dict | None:
    if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int) or not 30 <= lease_seconds <= 3600:
        raise ValueError("lease_seconds must be between 30 and 3600.")
    if worker_id is not None and (not isinstance(worker_id, str) or not worker_id.strip() or len(worker_id) > 80):
        raise ValueError("worker_id must contain 1 to 80 characters.")
    if max_active_jobs is not None and (isinstance(max_active_jobs, bool) or not isinstance(max_active_jobs, int) or not 1 <= max_active_jobs <= 4):
        raise ValueError("max_active_jobs must be between 1 and 4.")
    initialize_research_jobs_schema()
    now = _now()
    token = str(uuid.uuid4())
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        if worker_id is not None and max_active_jobs is not None:
            active = connection.execute(
                "SELECT COUNT(*) FROM research_jobs WHERE worker_id = ? AND status = 'running'",
                (worker_id,),
            ).fetchone()[0]
            if active >= max_active_jobs:
                return None
        query = """
            SELECT * FROM research_jobs
            WHERE status IN ('queued', 'retry_wait') AND available_at <= ?
        """
        values: list[Any] = [now.isoformat()]
        if job_id:
            query += " AND job_id = ?"
            values.append(job_id)
        query += " ORDER BY available_at, created_at, job_id LIMIT 1"
        row = connection.execute(query, values).fetchone()
        if row is None:
            return None
        checkpoint = _decode_checkpoint(row["checkpoint_json"])
        checkpoint_valid, checkpoint_reason = _validate_checkpoint(checkpoint, dict(row))
        if checkpoint and not checkpoint_valid:
            connection.execute("""
                INSERT INTO research_job_checkpoint_events
                (job_id, attempt_number, worker_id, event_type, reason, created_at)
                VALUES (?, ?, ?, 'checkpoint_rejected', ?, ?)
            """, (row["job_id"], row["attempts"], worker_id, checkpoint_reason, now.isoformat()))
            connection.execute("UPDATE research_jobs SET checkpoint_json = '{}' WHERE job_id = ?",
                               (row["job_id"],))
            row = connection.execute("SELECT * FROM research_jobs WHERE job_id = ?", (row["job_id"],)).fetchone()
        attempt = row["attempts"] + 1
        if checkpoint_valid and checkpoint:
            connection.execute("""
                INSERT INTO research_job_checkpoint_events
                (job_id, attempt_number, worker_id, event_type, reason, checkpoint_sequence, created_at)
                VALUES (?, ?, ?, 'checkpoint_replay_required', 'phase_outputs_not_persisted', ?, ?)
            """, (row["job_id"], attempt, worker_id, checkpoint.get("sequence"), now.isoformat()))
        expires = (now + timedelta(seconds=lease_seconds)).isoformat()
        connection.execute("""
            UPDATE research_jobs SET status = 'running', attempts = ?, lease_token = ?,
                lease_expires_at = ?, worker_id = ?, started_at = COALESCE(started_at, ?),
                updated_at = ?, error = NULL
            WHERE job_id = ?
        """, (attempt, token, expires, worker_id, now.isoformat(), now.isoformat(), row["job_id"]))
        connection.execute("""
            INSERT INTO research_job_attempts
            (job_id, attempt_number, status, lease_token, worker_id, started_at, checkpoint_json)
            VALUES (?, ?, 'running', ?, ?, ?, ?)
        """, (row["job_id"], attempt, token, worker_id, now.isoformat(), row["checkpoint_json"] or "{}"))
        claimed = connection.execute("SELECT * FROM research_jobs WHERE job_id = ?", (row["job_id"],)).fetchone()
    return {**_row(claimed), "lease_token": token}


def is_research_job_cancel_requested(job_id: str, lease_token: str, worker_id: str | None = None) -> bool:
    initialize_research_jobs_schema()
    now = _iso()
    with get_connection() as connection:
        row = connection.execute("""
            SELECT cancel_requested FROM research_jobs
            WHERE job_id = ? AND status = 'running' AND lease_token = ?
                AND lease_expires_at > ? AND (? IS NULL OR worker_id = ?)
        """, (job_id, lease_token, now, worker_id, worker_id)).fetchone()
    if row is None:
        raise ValueError("Research job lease is no longer valid.")
    return bool(row["cancel_requested"])


def save_research_job_checkpoint(job_id: str, lease_token: str, checkpoint: dict, worker_id: str | None = None) -> dict:
    if not isinstance(checkpoint, dict):
        raise ValueError("checkpoint must be an object.")
    initialize_research_jobs_schema()
    now = _iso()
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("""
            SELECT * FROM research_jobs
            WHERE job_id = ? AND status = 'running' AND lease_token = ?
                AND lease_expires_at > ? AND (? IS NULL OR worker_id = ?)
        """, (job_id, lease_token, now, worker_id, worker_id)).fetchone()
        if row is None:
            raise ValueError("Research job lease is no longer valid.")
        job = dict(row)
        previous = _decode_checkpoint(row["checkpoint_json"])
        valid, _ = _validate_checkpoint(previous, job)
        sequence = previous["sequence"] + 1 if valid else 1
        current_attempt = int(job["attempts"])
        if valid and int(previous.get("attempt_number", 0)) == current_attempt:
            previous_phase_index = RESEARCH_PHASES.index(previous["phase"])
            new_phase_index = RESEARCH_PHASES.index(LEGACY_PHASE_ALIASES.get(checkpoint.get("phase"), checkpoint.get("phase")))
            previous_completed = set(previous.get("completed_phases", []))
            new_completed = set(checkpoint.get("completed_phases", []))
            if new_phase_index < previous_phase_index:
                raise ValueError("checkpoint phase cannot move backwards within an attempt.")
            if not previous_completed.issubset(new_completed):
                raise ValueError("checkpoint cannot remove completed phases within an attempt.")
        sealed = _seal_checkpoint(job, checkpoint, sequence, current_attempt)
        encoded = _json(sealed)
        connection.execute("UPDATE research_jobs SET checkpoint_json = ?, updated_at = ? WHERE job_id = ?",
                           (encoded, now, job_id))
        connection.execute("UPDATE research_job_attempts SET checkpoint_json = ? WHERE job_id = ? AND lease_token = ?",
                           (encoded, job_id, lease_token))
        connection.execute("""
            INSERT INTO research_job_checkpoint_events
            (job_id, attempt_number, worker_id, event_type, reason, checkpoint_sequence, created_at)
            VALUES (?, ?, ?, 'checkpoint_saved', 'verified_phase_progress', ?, ?)
        """, (job_id, current_attempt, worker_id, sequence, now))
    return {"job_id": job_id, "checkpoint_saved": True,
            "checkpoint_sequence": sequence, "checkpoint_version": CHECKPOINT_SCHEMA_VERSION,
            "updated_at": now}


def complete_research_job(job_id: str, lease_token: str, result: dict, worker_id: str | None = None) -> dict:
    if not isinstance(result, dict):
        raise ValueError("Research job result must be an object.")
    initialize_research_jobs_schema()
    now = _iso()
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT attempts, cancel_requested FROM research_jobs WHERE job_id = ? AND status = 'running' AND lease_token = ? AND lease_expires_at > ? AND (? IS NULL OR worker_id = ?)",
            (job_id, lease_token, now, worker_id, worker_id),
        ).fetchone()
        if row is None:
            raise ValueError("Research job lease is no longer valid.")
        status = "cancelled" if row["cancel_requested"] else "completed"
        connection.execute("""
            UPDATE research_jobs SET status = ?, result_json = ?, lease_token = NULL,
                lease_expires_at = NULL, worker_id = NULL, completed_at = ?, updated_at = ?
            WHERE job_id = ?
        """, (status, _json(result), now, now, job_id))
        connection.execute("""
            UPDATE research_job_attempts SET status = ?, finished_at = ?
            WHERE job_id = ? AND attempt_number = ?
        """, (status, now, job_id, row["attempts"]))
    return {"job_id": job_id, "status": status, "completed_at": now}


def fail_research_job(job_id: str, lease_token: str, error: str, retryable: bool | None = None,
                      retry_delay_seconds: int | None = None, worker_id: str | None = None) -> dict:
    if not isinstance(error, str) or not error.strip():
        raise ValueError("A failure reason is required.")
    if retry_delay_seconds is not None and (isinstance(retry_delay_seconds, bool) or not isinstance(retry_delay_seconds, int) or not 1 <= retry_delay_seconds <= 3600):
        raise ValueError("retry_delay_seconds must be between 1 and 3600.")
    if retryable is None:
        retryable = _classify_retryable_error(error)
    initialize_research_jobs_schema()
    now = _now()
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("""
            SELECT attempts, max_attempts, cancel_requested FROM research_jobs
            WHERE job_id = ? AND status = 'running' AND lease_token = ? AND lease_expires_at > ?
                AND (? IS NULL OR worker_id = ?)
        """, (job_id, lease_token, now.isoformat(), worker_id, worker_id)).fetchone()
        if row is None:
            raise ValueError("Research job lease is no longer valid.")
        if row["cancel_requested"]:
            status, available = "cancelled", now
        elif retryable and row["attempts"] < row["max_attempts"]:
            delay = retry_delay_seconds if retry_delay_seconds is not None else min(900, 15 * (2 ** (row["attempts"] - 1)))
            status, available = "retry_wait", now + timedelta(seconds=delay)
        else:
            status, available = "failed", now
        message = error.strip()[:1000]
        connection.execute("""
            UPDATE research_jobs SET status = ?, error = ?, available_at = ?,
                lease_token = NULL, lease_expires_at = NULL, worker_id = NULL,
                completed_at = ?, updated_at = ?
            WHERE job_id = ?
        """, (status, message, available.isoformat(), now.isoformat() if status in {"failed", "cancelled"} else None, now.isoformat(), job_id))
        connection.execute("""
            UPDATE research_job_attempts SET status = ?, finished_at = ?, error = ?
            WHERE job_id = ? AND attempt_number = ?
        """, (status, now.isoformat(), message, job_id, row["attempts"]))
    return {"job_id": job_id, "status": status, "error": message}


def cancel_research_job(job_id: str) -> dict:
    initialize_research_jobs_schema()
    now = _iso()
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT status, attempts, cancel_requested FROM research_jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            return None
        if row["status"] in {"queued", "retry_wait"}:
            status = "cancelled"
            connection.execute("""
                UPDATE research_jobs SET status = 'cancelled', completed_at = ?, updated_at = ?
                WHERE job_id = ?
            """, (now, now, job_id))
        elif row["status"] == "running":
            status = "running"
            connection.execute("""
                UPDATE research_jobs SET cancel_requested = 1,
                    cancel_requested_at = COALESCE(cancel_requested_at, ?), updated_at = ?
                WHERE job_id = ?
            """, (now, now, job_id))
            if not row["cancel_requested"]:
                connection.execute("""
                    INSERT INTO research_job_checkpoint_events
                    (job_id, attempt_number, event_type, reason, created_at)
                    VALUES (?, ?, 'cancel_requested', 'cooperative_cancellation_requested', ?)
                """, (job_id, row["attempts"], now))
        else:
            status = row["status"]
    return {"job_id": job_id, "status": status, "cancel_requested": status == "running"}


def recover_stale_research_jobs(lease_grace_seconds: int = 0) -> dict:
    if isinstance(lease_grace_seconds, bool) or not isinstance(lease_grace_seconds, int) or not 0 <= lease_grace_seconds <= 300:
        raise ValueError("lease_grace_seconds must be between 0 and 300.")
    initialize_research_jobs_schema()
    cutoff = (_now() - timedelta(seconds=lease_grace_seconds)).isoformat()
    now_dt = _now()
    now = now_dt.isoformat()
    recovered = terminal = 0
    recovery_ids = []
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        rows = connection.execute("""
            SELECT job_id, attempts, max_attempts, recovery_count, cancel_requested,
                   worker_id, lease_expires_at
            FROM research_jobs
            WHERE status = 'running' AND lease_expires_at IS NOT NULL AND lease_expires_at <= ?
            ORDER BY lease_expires_at, created_at, job_id
        """, (cutoff,)).fetchall()
        for row in rows:
            if row["cancel_requested"]:
                status = "cancelled"
            elif row["attempts"] < row["max_attempts"]:
                status = "retry_wait"
            else:
                status = "failed"
            recovery_number = row["recovery_count"] + 1
            # Retry delay grows with the failed attempt and remains bounded.
            delay = min(900, 15 * (2 ** max(0, row["attempts"] - 1)))
            available = now_dt + timedelta(seconds=delay) if status == "retry_wait" else now_dt
            cursor = connection.execute("""
                UPDATE research_jobs SET status = ?, recovery_count = ?,
                    error = 'Worker lease expired.', available_at = ?,
                    lease_token = NULL, lease_expires_at = NULL, worker_id = NULL,
                    updated_at = ?, completed_at = ?
                WHERE job_id = ? AND status = 'running'
                    AND lease_expires_at IS NOT NULL AND lease_expires_at <= ?
            """, (status, recovery_number, available.isoformat(), now,
                  now if status in {"failed", "cancelled"} else None,
                  row["job_id"], cutoff))
            if cursor.rowcount != 1:
                continue
            connection.execute("""
                UPDATE research_job_attempts SET status = 'interrupted', finished_at = ?,
                    error = 'Worker lease expired.'
                WHERE job_id = ? AND attempt_number = ? AND status = 'running'
            """, (now, row["job_id"], row["attempts"]))
            connection.execute("""
                INSERT INTO research_job_recoveries
                (job_id, attempt_number, recovery_number, previous_worker_id,
                 previous_lease_expires_at, outcome, recovered_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (row["job_id"], row["attempts"], recovery_number, row["worker_id"],
                  row["lease_expires_at"], status, now))
            recovery_ids.append(row["job_id"])
            if status == "retry_wait":
                recovered += 1
            else:
                terminal += 1
    return {"recovered_for_retry": recovered, "terminal": terminal,
            "recovered_job_ids": recovery_ids, "recovery_policy": "Expired leases only; bounded by max_attempts.",
            "research_only": True, "broker_orders_enabled": False}


def get_research_job_recovery_status(job_id: str) -> dict | None:
    job = get_research_job(job_id)
    if job is None:
        return None
    checkpoint = job.get("checkpoint") or {}
    events = list_research_job_checkpoint_events(job_id, limit=100)
    return {
        "job_id": job_id,
        "job_status": job["status"],
        "attempts": job["attempts"],
        "max_attempts": job["max_attempts"],
        "checkpoint_status": job["checkpoint_status"],
        "checkpoint_sequence": job.get("checkpoint_sequence"),
        "checkpoint_phase": checkpoint.get("phase"),
        "checkpoint_attempt_number": job.get("checkpoint_attempt_number"),
        "recovery_policy": "replay_from_start",
        "resumable": False,
        "recovery_reason": job["checkpoint_recovery"]["reason"],
        "checkpoint_events": events["items"],
        "research_only": True,
        "broker_orders_enabled": False,
    }


def list_research_job_checkpoint_events(job_id: str, limit: int = 100) -> dict:
    if not isinstance(job_id, str) or not job_id.strip():
        raise ValueError("job_id is required.")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500.")
    initialize_research_jobs_schema()
    with get_connection() as connection:
        rows = connection.execute("""
            SELECT event_id, job_id, attempt_number, worker_id, event_type,
                   reason, checkpoint_sequence, created_at
            FROM research_job_checkpoint_events
            WHERE job_id = ? ORDER BY event_id DESC LIMIT ?
        """, (job_id, limit)).fetchall()
    return {"items": [dict(row) for row in rows], "total": len(rows),
            "research_only": True, "broker_orders_enabled": False}


def list_research_job_recoveries(job_id: str | None = None, limit: int = 100) -> dict:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500.")
    initialize_research_jobs_schema()
    with get_connection() as connection:
        if job_id:
            rows = connection.execute("""
                SELECT * FROM research_job_recoveries WHERE job_id = ?
                ORDER BY recovery_id DESC LIMIT ?
            """, (job_id, limit)).fetchall()
        else:
            rows = connection.execute("""
                SELECT * FROM research_job_recoveries
                ORDER BY recovery_id DESC LIMIT ?
            """, (limit,)).fetchall()
    return {"items": [dict(row) for row in rows], "total": len(rows),
            "research_only": True, "broker_orders_enabled": False}


def _classify_retryable_error(error: str) -> bool:
    message = str(error).strip().lower()
    permanent_markers = ("unsupported", "invalid", "not found", "permission denied", "validation")
    return not any(marker in message for marker in permanent_markers)


def execute_research_job(job_id: str) -> dict:
    claimed = claim_research_job(job_id=job_id)
    if claimed is None:
        existing = get_research_job(job_id)
        if existing is None:
            raise LookupError("Research job not found.")
        raise ValueError("Research job is not currently eligible to run.")
    from app.services.orchestrator import run_research_cycle
    try:
        result = run_research_cycle(
            symbol=claimed["symbol"], timeframe=claimed["timeframe"],
            limit=claimed["candle_limit"],
        )
        return complete_research_job(job_id, claimed["lease_token"], result)
    except Exception as exc:
        fail_research_job(job_id, claimed["lease_token"], str(exc))
        raise


def renew_research_job_lease(job_id: str, lease_token: str, lease_seconds: int = 900, worker_id: str | None = None) -> dict:
    if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int) or not 30 <= lease_seconds <= 3600:
        raise ValueError("lease_seconds must be between 30 and 3600.")
    initialize_research_jobs_schema()
    now = _now()
    expires = (now + timedelta(seconds=lease_seconds)).isoformat()
    with get_connection() as connection:
        cursor = connection.execute("""
            UPDATE research_jobs SET lease_expires_at = ?, updated_at = ?
            WHERE job_id = ? AND status = 'running' AND lease_token = ?
                AND lease_expires_at > ? AND (? IS NULL OR worker_id = ?)
        """, (expires, now.isoformat(), job_id, lease_token, now.isoformat(), worker_id, worker_id))
        if cursor.rowcount != 1:
            raise ValueError("Research job lease is no longer valid.")
    return {"job_id": job_id, "lease_expires_at": expires, "renewed": True}


def get_research_job_metrics() -> dict:
    initialize_research_jobs_schema()
    with get_connection() as connection:
        rows = connection.execute("""
            SELECT status, COUNT(*) AS count
            FROM research_jobs GROUP BY status
        """).fetchall()
        attempts = connection.execute("""
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN status IN ('completed', 'failed', 'cancelled', 'interrupted') THEN 1 ELSE 0 END) AS finished
            FROM research_job_attempts
        """).fetchone()
        oldest = connection.execute("""
            SELECT MIN(created_at) AS oldest_queued_at
            FROM research_jobs WHERE status IN ('queued', 'retry_wait')
        """).fetchone()
        checkpoint_events = connection.execute("""
            SELECT event_type, COUNT(*) AS count
            FROM research_job_checkpoint_events GROUP BY event_type
        """).fetchall()
    counts = {status: 0 for status in JOB_STATUSES}
    counts.update({row["status"]: row["count"] for row in rows})
    return {
        "total_jobs": sum(counts.values()),
        "by_status": counts,
        "active_jobs": counts["running"],
        "waiting_jobs": counts["queued"] + counts["retry_wait"],
        "terminal_jobs": counts["completed"] + counts["failed"] + counts["cancelled"],
        "attempts_total": attempts["total"] or 0,
        "attempts_finished": attempts["finished"] or 0,
        "checkpoint_events": {row["event_type"]: row["count"] for row in checkpoint_events},
        "checkpoint_recovery_policy": "replay_from_start",
        "checkpoint_resume_enabled": False,
        "oldest_waiting_job_at": oldest["oldest_queued_at"],
        "research_only": True,
        "broker_orders_enabled": False,
    }

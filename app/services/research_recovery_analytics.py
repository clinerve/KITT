from __future__ import annotations

from collections import Counter, defaultdict

from app.db.database import get_connection
from app.services.research_jobs import initialize_research_jobs_schema
from app.services.research_phase_artifacts import initialize_phase_artifacts_schema


def get_research_recovery_analytics(job_id: str | None = None, limit: int = 100) -> dict | None:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500.")
    initialize_research_jobs_schema()
    initialize_phase_artifacts_schema()
    with get_connection() as connection:
        if job_id is not None and connection.execute(
            "SELECT 1 FROM research_jobs WHERE job_id = ?", (job_id,)
        ).fetchone() is None:
            return None

        where = "WHERE job_id = ?" if job_id is not None else ""
        params = (job_id,) if job_id is not None else ()
        attempts = connection.execute(
            f"""SELECT job_id, attempt_number, status, worker_id, started_at,
                       finished_at, error
                FROM research_job_attempts {where}
                ORDER BY started_at DESC, attempt_id DESC LIMIT ?""",
            (*params, limit + 1),
        ).fetchall()
        recoveries = connection.execute(
            f"""SELECT job_id, attempt_number, recovery_number, previous_worker_id,
                       outcome, recovered_at
                FROM research_job_recoveries {where}
                ORDER BY recovered_at DESC, recovery_id DESC LIMIT ?""",
            (*params, limit + 1),
        ).fetchall()
        events = connection.execute(
            f"""SELECT job_id, attempt_number, worker_id, event_type, reason, created_at
                FROM research_job_checkpoint_events {where}
                ORDER BY event_id DESC LIMIT ?""",
            (*params, (limit * 5) + 1),
        ).fetchall()
        artifacts = connection.execute(
            f"""SELECT job_id, phase, attempt_number, COUNT(*) AS artifact_count
                FROM research_job_phase_artifacts {where}
                GROUP BY job_id, phase, attempt_number""",
            params,
        ).fetchall()

    truncation = {
        "attempts": len(attempts) > limit,
        "recoveries": len(recoveries) > limit,
        "checkpoint_events": len(events) > limit * 5,
    }
    attempts = attempts[:limit]
    recoveries = recoveries[:limit]
    events = events[:limit * 5]

    attempt_statuses = Counter(row["status"] for row in attempts)
    recovery_outcomes = Counter(row["outcome"] for row in recoveries)
    event_types = Counter(row["event_type"] for row in events)
    per_job = defaultdict(lambda: {
        "attempt_count": 0, "recovery_count": 0, "checkpoint_event_count": 0,
        "artifact_count": 0, "attempt_statuses": Counter(),
        "recovery_outcomes": Counter(), "phase_artifacts": Counter(),
        "event_types": Counter(),
    })
    for row in attempts:
        item = per_job[row["job_id"]]
        item["attempt_count"] += 1
        item["attempt_statuses"][row["status"]] += 1
    for row in recoveries:
        item = per_job[row["job_id"]]
        item["recovery_count"] += 1
        item["recovery_outcomes"][row["outcome"]] += 1
    for row in events:
        item = per_job[row["job_id"]]
        item["checkpoint_event_count"] += 1
        item["event_types"][row["event_type"]] += 1
    for row in artifacts:
        item = per_job[row["job_id"]]
        item["artifact_count"] += row["artifact_count"]
        item["phase_artifacts"][row["phase"]] += row["artifact_count"]

    jobs = []
    for identifier, item in per_job.items():
        jobs.append({
            "job_id": identifier,
            "attempt_count": item["attempt_count"],
            "recovery_count": item["recovery_count"],
            "checkpoint_event_count": item["checkpoint_event_count"],
            "artifact_count": item["artifact_count"],
            "attempt_statuses": dict(item["attempt_statuses"]),
            "recovery_outcomes": dict(item["recovery_outcomes"]),
            "phase_artifacts": dict(item["phase_artifacts"]),
            "event_types": dict(item["event_types"]),
        })
    jobs.sort(key=lambda item: item["job_id"])
    return {
        "scope": "job" if job_id is not None else "global",
        "job_id": job_id,
        "limits": {"attempts": limit, "recoveries": limit, "checkpoint_events": limit * 5},
        "truncation": truncation,
        "has_more_records": any(truncation.values()),
        "observed_attempts": len(attempts),
        "observed_recoveries": len(recoveries),
        "observed_checkpoint_events": len(events),
        "attempt_statuses": dict(attempt_statuses),
        "recovery_outcomes": dict(recovery_outcomes),
        "checkpoint_event_types": dict(event_types),
        "jobs": jobs,
        "analytics_note": (
            "Attempt, recovery, and checkpoint-event counts reflect the most recent bounded records; "
            "truncation flags indicate when additional records exist. Artifact counts cover all stored attempts."
        ),
        "research_only": True,
        "broker_orders_enabled": False,
    }

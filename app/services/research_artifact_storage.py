from __future__ import annotations

from collections import defaultdict

from app.db.database import get_connection
from app.services.research_phase_artifacts import initialize_phase_artifacts_schema

MAX_ARTIFACT_BYTES_PER_JOB = 8 * 1024 * 1024
MAX_ARTIFACT_BYTES_GLOBAL = 128 * 1024 * 1024
WARNING_RATIO = 0.80


def get_research_artifact_storage_report(job_id: str | None = None) -> dict | None:
    initialize_phase_artifacts_schema()
    with get_connection() as connection:
        if job_id is not None and connection.execute(
            "SELECT 1 FROM research_jobs WHERE job_id = ?", (job_id,)
        ).fetchone() is None:
            return None
        where = "WHERE job_id = ?" if job_id is not None else ""
        params = (job_id,) if job_id is not None else ()
        rows = connection.execute(
            f"""SELECT job_id, phase, attempt_number, COUNT(*) AS artifact_count,
                       COALESCE(SUM(length(CAST(payload_json AS BLOB))), 0) AS payload_bytes,
                       MIN(created_at) AS first_created_at, MAX(created_at) AS last_created_at
                FROM research_job_phase_artifacts {where}
                GROUP BY job_id, phase, attempt_number ORDER BY job_id, phase, attempt_number""",
            params,
        ).fetchall()
        totals = connection.execute(
            f"""SELECT COUNT(*) AS artifact_count,
                       COALESCE(SUM(length(CAST(payload_json AS BLOB))), 0) AS payload_bytes,
                       COUNT(DISTINCT job_id) AS job_count
                FROM research_job_phase_artifacts {where}""", params,
        ).fetchone()

    jobs = defaultdict(lambda: {
        "artifact_count": 0, "payload_bytes": 0, "phases": {}, "attempts": set(),
        "first_created_at": None, "last_created_at": None,
    })
    for row in rows:
        item = jobs[row["job_id"]]
        item["artifact_count"] += row["artifact_count"]
        item["payload_bytes"] += row["payload_bytes"]
        item["attempts"].add(row["attempt_number"])
        phase = item["phases"].setdefault(row["phase"], {
            "artifact_count": 0, "payload_bytes": 0, "attempts": [],
        })
        phase["artifact_count"] += row["artifact_count"]
        phase["payload_bytes"] += row["payload_bytes"]
        phase["attempts"].append(row["attempt_number"])
        first, last = row["first_created_at"], row["last_created_at"]
        if first and (item["first_created_at"] is None or first < item["first_created_at"]):
            item["first_created_at"] = first
        if last and (item["last_created_at"] is None or last > item["last_created_at"]):
            item["last_created_at"] = last

    job_items = []
    for identifier, item in jobs.items():
        ratio = item["payload_bytes"] / MAX_ARTIFACT_BYTES_PER_JOB
        job_items.append({
            "job_id": identifier, "artifact_count": item["artifact_count"],
            "payload_bytes": item["payload_bytes"], "attempt_count": len(item["attempts"]),
            "first_created_at": item["first_created_at"], "last_created_at": item["last_created_at"],
            "quota_bytes": MAX_ARTIFACT_BYTES_PER_JOB, "quota_ratio": round(ratio, 4),
            "quota_warning": ratio >= WARNING_RATIO, "phases": item["phases"],
        })
    global_ratio = totals["payload_bytes"] / MAX_ARTIFACT_BYTES_GLOBAL
    return {
        "scope": "job" if job_id is not None else "global", "job_id": job_id,
        "artifact_count": totals["artifact_count"], "job_count": totals["job_count"],
        "payload_bytes": totals["payload_bytes"], "global_quota_bytes": MAX_ARTIFACT_BYTES_GLOBAL,
        "global_quota_ratio": round(global_ratio, 4), "global_quota_warning": global_ratio >= WARNING_RATIO,
        "per_job_quota_bytes": MAX_ARTIFACT_BYTES_PER_JOB, "jobs": job_items,
        "retention_policy": "immutable_no_automatic_deletion", "destructive_cleanup_enabled": False,
        "research_only": True, "broker_orders_enabled": False,
    }

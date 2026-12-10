from __future__ import annotations

from datetime import datetime, timedelta, timezone
from app.db.database import get_connection


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def initialize_worker_registry_schema() -> None:
    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS research_workers (
                worker_id TEXT PRIMARY KEY,
                process_id INTEGER,
                hostname TEXT NOT NULL,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                last_heartbeat_at TEXT NOT NULL,
                stopped_at TEXT,
                metadata_json TEXT NOT NULL DEFAULT '{}'
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS research_worker_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                worker_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                severity TEXT NOT NULL DEFAULT 'info',
                details_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_research_worker_events_time
            ON research_worker_events(worker_id, created_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_research_workers_heartbeat
            ON research_workers(status, last_heartbeat_at)
        """)


def register_research_worker(worker_id: str, process_id: int, hostname: str,
                             metadata: dict | None = None) -> dict:
    if not worker_id or len(worker_id) > 80:
        raise ValueError("worker_id must contain 1 to 80 characters.")
    if isinstance(process_id, bool) or not isinstance(process_id, int) or process_id < 1:
        raise ValueError("process_id must be a positive integer.")
    if not isinstance(hostname, str) or not hostname.strip() or len(hostname) > 255:
        raise ValueError("hostname must contain 1 to 255 characters.")
    import json
    initialize_worker_registry_schema()
    now = _now()
    with get_connection() as connection:
        connection.execute("""
            INSERT INTO research_workers (
                worker_id, process_id, hostname, status, started_at,
                last_heartbeat_at, stopped_at, metadata_json
            ) VALUES (?, ?, ?, 'online', ?, ?, NULL, ?)
            ON CONFLICT(worker_id) DO UPDATE SET
                process_id=excluded.process_id, hostname=excluded.hostname,
                status='online', started_at=excluded.started_at,
                last_heartbeat_at=excluded.last_heartbeat_at,
                stopped_at=NULL, metadata_json=excluded.metadata_json
        """, (worker_id, process_id, hostname.strip(), now, now,
              json.dumps(metadata or {}, sort_keys=True)))
    record_research_worker_event(worker_id, "registered", {"process_id": process_id, "hostname": hostname.strip()})
    return {"worker_id": worker_id, "status": "online", "last_heartbeat_at": now}


def heartbeat_research_worker(worker_id: str) -> dict:
    initialize_worker_registry_schema()
    now = _now()
    with get_connection() as connection:
        cursor = connection.execute("""
            UPDATE research_workers SET last_heartbeat_at = ?, status = 'online'
            WHERE worker_id = ? AND status IN ('online', 'stale')
        """, (now, worker_id))
        if cursor.rowcount != 1:
            raise ValueError("Research worker is not registered as online.")
    return {"worker_id": worker_id, "last_heartbeat_at": now, "renewed": True}


def mark_research_worker_offline(worker_id: str) -> dict:
    initialize_worker_registry_schema()
    now = _now()
    with get_connection() as connection:
        connection.execute("""
            UPDATE research_workers SET status = 'offline', stopped_at = ?
            WHERE worker_id = ?
        """, (now, worker_id))
    record_research_worker_event(worker_id, "stopped", {})
    return {"worker_id": worker_id, "status": "offline", "stopped_at": now}


def list_research_workers(stale_after_seconds: int = 180) -> dict:
    if isinstance(stale_after_seconds, bool) or not isinstance(stale_after_seconds, int) or not 15 <= stale_after_seconds <= 3600:
        raise ValueError("stale_after_seconds must be between 15 and 3600.")
    initialize_worker_registry_schema()
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=stale_after_seconds)).isoformat()
    now = _now()
    with get_connection() as connection:
        connection.execute("""
            UPDATE research_workers SET status = 'stale'
            WHERE status = 'online' AND last_heartbeat_at <= ?
        """, (cutoff,))
        rows = connection.execute("""
            SELECT worker_id, process_id, hostname, status, started_at,
                   last_heartbeat_at, stopped_at, metadata_json
            FROM research_workers ORDER BY started_at DESC LIMIT 100
        """).fetchall()
    import json
    items = []
    for row in rows:
        item = dict(row)
        item["metadata"] = json.loads(item.pop("metadata_json") or "{}")
        items.append(item)
    return {
        "items": items,
        "total": len(items),
        "online": sum(item["status"] == "online" for item in items),
        "stale": sum(item["status"] == "stale" for item in items),
        "offline": sum(item["status"] == "offline" for item in items),
        "checked_at": now,
        "stale_after_seconds": stale_after_seconds,
        "research_only": True,
        "broker_orders_enabled": False,
    }


def record_research_worker_event(worker_id: str, event_type: str, details: dict | None = None,
                                 severity: str = "info") -> dict:
    import json
    if not isinstance(worker_id, str) or not worker_id.strip() or len(worker_id) > 80:
        raise ValueError("worker_id must contain 1 to 80 characters.")
    if not isinstance(event_type, str) or not event_type.strip() or len(event_type) > 80:
        raise ValueError("event_type must contain 1 to 80 characters.")
    if severity not in {"info", "warning", "error"}:
        raise ValueError("Unsupported event severity.")
    if details is not None and not isinstance(details, dict):
        raise ValueError("details must be an object.")
    initialize_worker_registry_schema()
    now = _now()
    with get_connection() as connection:
        connection.execute("""
            INSERT INTO research_worker_events (worker_id, event_type, severity, details_json, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (worker_id, event_type.strip(), severity,
              json.dumps(details or {}, sort_keys=True, default=str), now))
    return {"worker_id": worker_id, "event_type": event_type.strip(), "created_at": now}


def list_research_worker_events(worker_id: str | None = None, limit: int = 100) -> dict:
    import json
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500.")
    initialize_worker_registry_schema()
    with get_connection() as connection:
        if worker_id is None:
            rows = connection.execute("""
                SELECT event_id, worker_id, event_type, severity, details_json, created_at
                FROM research_worker_events ORDER BY event_id DESC LIMIT ?
            """, (limit,)).fetchall()
        else:
            rows = connection.execute("""
                SELECT event_id, worker_id, event_type, severity, details_json, created_at
                FROM research_worker_events WHERE worker_id = ? ORDER BY event_id DESC LIMIT ?
            """, (worker_id, limit)).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["details"] = json.loads(item.pop("details_json") or "{}")
        items.append(item)
    return {"items": items, "total": len(items), "research_only": True,
            "broker_orders_enabled": False}


def reconcile_research_workers(stale_after_seconds: int = 180) -> dict:
    from app.services.research_jobs import initialize_research_jobs_schema
    initialize_research_jobs_schema()
    report = list_research_workers(stale_after_seconds)
    now = _now()
    with get_connection() as connection:
        rows = connection.execute("""
            SELECT worker_id, COUNT(*) AS active_jobs,
                   SUM(CASE WHEN lease_expires_at <= ? THEN 1 ELSE 0 END) AS expired_jobs
            FROM research_jobs
            WHERE status = 'running' AND worker_id IS NOT NULL
            GROUP BY worker_id
        """, (now,)).fetchall()
    ownership = {row["worker_id"]: {"active_jobs": row["active_jobs"],
                                    "expired_jobs": row["expired_jobs"] or 0}
                 for row in rows}
    stale_ids = {item["worker_id"] for item in report["items"] if item["status"] in {"stale", "offline"}}
    stranded = [{"worker_id": worker_id, **counts}
                for worker_id, counts in ownership.items()
                if worker_id in stale_ids]
    return {**report, "job_ownership": ownership, "stranded_worker_jobs": stranded,
            "recoverable_expired_jobs": sum(item["expired_jobs"] for item in stranded),
            "recovery_policy": "Only expired job leases are eligible for recovery."}

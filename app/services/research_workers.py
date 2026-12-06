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

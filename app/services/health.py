from __future__ import annotations

from datetime import datetime, timezone

from app.db.database import get_database_health
from app.services.feed_monitor import get_feed_summary
from app.services.research_audit import verify_research_audit_chain


def get_system_health():
    checked_at = datetime.now(timezone.utc).isoformat()
    components = {}

    try:
        database = get_database_health()
        components["database"] = {
            "status": database.get("status", "unknown"),
            "database": database.get("database", "unknown"),
        }
    except Exception as exc:
        components["database"] = {
            "status": "unhealthy", "error": str(exc)[:200],
        }

    try:
        feed = get_feed_summary()
        if feed["failed"]:
            feed_status = "unhealthy"
        elif feed["warning"]:
            feed_status = "degraded"
        elif feed["tracked_feeds"]:
            feed_status = "healthy"
        else:
            feed_status = "unknown"
        components["market_data_feeds"] = {
            "status": feed_status,
            "tracked": feed["tracked_feeds"],
            "healthy": feed["healthy"],
            "warning": feed["warning"],
            "failed": feed["failed"],
            "checked_at": feed["checked_at"],
        }
    except Exception as exc:
        components["market_data_feeds"] = {
            "status": "unhealthy", "error": str(exc)[:200],
        }

    try:
        audit = verify_research_audit_chain()
        components["research_audit"] = {
            "status": "healthy" if audit["valid"] else "unhealthy",
            "event_count": audit["event_count"],
            "head_hash": audit["head_hash"],
        }
    except Exception as exc:
        components["research_audit"] = {
            "status": "unhealthy", "error": str(exc)[:200],
        }

    statuses = [item["status"] for item in components.values()]
    if "unhealthy" in statuses:
        overall = "unhealthy"
    elif "degraded" in statuses:
        overall = "degraded"
    elif all(status == "healthy" for status in statuses):
        overall = "healthy"
    else:
        overall = "unknown"

    return {
        "system": "KITT",
        "status": overall,
        "mode": "paper",
        "timestamp": checked_at,
        "components": components,
        "health_semantics": {
            "unknown": "A component has not reported enough information to assert health.",
            "degraded": "A component is operating with warnings.",
            "unhealthy": "A component check failed or reported a failed state.",
        },
    }

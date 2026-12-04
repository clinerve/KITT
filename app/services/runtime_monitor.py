
from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from app.services.feed_monitor import get_feed_summary


DB_PATH = Path("storage/kitt.db")
_STARTED_AT = time.monotonic()


def _database_check():
    try:
        with sqlite3.connect(DB_PATH, timeout=3) as conn:
            conn.execute("SELECT 1")
        return {"status": "healthy"}
    except Exception as exc:
        return {
            "status": "failed",
            "message": str(exc)[:200],
        }


def get_runtime_report():
    database = _database_check()

    try:
        feeds = get_feed_summary()
        feed_status = "available" if feeds["tracked_feeds"] else "unavailable"
    except Exception as exc:
        feeds = {"message": str(exc)[:200]}
        feed_status = "failed"

    modules = {
        "database": database,
        "market_feed": {
            "status": feed_status,
            "summary": feeds,
        },
    }

    failures = [
        name for name, value in modules.items()
        if value.get("status") == "failed"
    ]

    overall = "degraded" if failures else (
        "operational" if database["status"] == "healthy" else "degraded"
    )

    return {
        "system": "KITT",
        "status": overall,
        "runtime_seconds": round(time.monotonic() - _STARTED_AT, 2),
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "modules": modules,
        "failures": failures,
        "execution_policy": {
            "research_engine": True,
            "paper_simulation": True,
            "broker_order_execution": False,
        },
    }

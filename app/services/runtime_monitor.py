
from __future__ import annotations

import sqlite3
import time

from datetime import datetime, timezone
from pathlib import Path

from app.services.feed_monitor import get_feed_summary


ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "storage" / "kitt.db"

_STARTED_AT = time.monotonic()


def _database_check():
    try:
        DB_PATH.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        with sqlite3.connect(
            str(DB_PATH),
            timeout=5,
        ) as conn:
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("SELECT 1")

        return {
            "status": "healthy",
            "database": "SQLite",
        }

    except Exception as exc:
        return {
            "status": "failed",
            "message": str(exc)[:200],
        }


def _feed_check():
    try:
        feeds = get_feed_summary()

        if feeds["failed"]:
            status = "failed"
        elif feeds["warning"]:
            status = "warning"
        elif feeds["healthy"]:
            status = "healthy"
        else:
            status = "not_configured"

        return {
            "status": status,
            "summary": feeds,
        }

    except Exception as exc:
        return {
            "status": "failed",
            "message": str(exc)[:200],
        }


def get_runtime_report():
    database = _database_check()
    market_feed = _feed_check()

    modules = {
        "database": database,
        "market_feed": market_feed,
    }

    failures = [
        name
        for name, module in modules.items()
        if module["status"] == "failed"
    ]

    warnings = [
        name
        for name, module in modules.items()
        if module["status"] in {
            "warning",
            "not_configured",
        }
    ]

    if failures:
        overall = "degraded"
    elif warnings:
        overall = "operational_with_warnings"
    else:
        overall = "operational"

    return {
        "system": "KITT",
        "status": overall,
        "runtime_seconds": round(
            time.monotonic() - _STARTED_AT,
            2,
        ),
        "checked_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "modules": modules,
        "failures": failures,
        "warnings": warnings,
        "execution_policy": {
            "market_research": True,
            "paper_simulation": True,
            "broker_order_execution": False,
        },
    }

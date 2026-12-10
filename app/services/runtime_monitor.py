
from __future__ import annotations

import sqlite3
import time

from datetime import datetime, timezone
from pathlib import Path

from app.services.feed_monitor import get_feed_summary
from app.services.research_worker import research_worker_manager


ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "storage" / "kitt.db"

_STARTED_AT = time.monotonic()

SCHEMA_COMPONENTS = {
    "research_setups": (
        "kitt_research_setups",
        "kitt_setup_lifecycle",
        "kitt_setup_events",
    ),
    "demo_simulation": (
        "kitt_demo_accounts",
        "kitt_demo_positions",
        "kitt_demo_ledger",
    ),
    "activity_centre": (
        "kitt_activity_log",
    ),
    "orchestration": (
        "kitt_orchestration_runs",
    ),
    "research_jobs": (
        "research_jobs",
        "research_job_attempts",
    ),
    "research_worker_registry": (
        "research_workers",
    ),
}


def _database_check():
    started = time.perf_counter()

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
            "latency_ms": round(
                (time.perf_counter() - started) * 1000,
                2,
            ),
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


def _schema_check(component: str, required_tables: tuple[str, ...]):
    if not DB_PATH.exists():
        return {
            "status": "not_configured",
            "required_tables": list(required_tables),
            "available_tables": [],
            "missing_tables": list(required_tables),
        }

    try:
        with sqlite3.connect(
            str(DB_PATH),
            timeout=5,
        ) as conn:
            rows = conn.execute(
                """
                SELECT name
                FROM sqlite_master
                WHERE type = 'table'
                """
            ).fetchall()

        available = {
            row[0]
            for row in rows
        }

        present = [
            table
            for table in required_tables
            if table in available
        ]

        missing = [
            table
            for table in required_tables
            if table not in available
        ]

        if not missing:
            status = "healthy"
        elif not present:
            status = "not_configured"
        else:
            status = "warning"

        return {
            "status": status,
            "required_tables": list(required_tables),
            "available_tables": present,
            "missing_tables": missing,
        }

    except Exception as exc:
        return {
            "status": "failed",
            "message": str(exc)[:200],
        }


def get_runtime_report():
    modules = {
        "database": _database_check(),
        "market_feed": _feed_check(),
    }

    for component, tables in SCHEMA_COMPONENTS.items():
        modules[component] = _schema_check(component, tables)

    worker = research_worker_manager.status()
    modules["research_workers"] = {
        "status": "healthy" if worker["running"] else "not_configured",
        **worker,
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

    healthy = sum(
        module["status"] == "healthy"
        for module in modules.values()
    )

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
        "summary": {
            "total_components": len(modules),
            "healthy": healthy,
            "warning": sum(
                module["status"] == "warning"
                for module in modules.values()
            ),
            "failed": len(failures),
            "not_configured": sum(
                module["status"] == "not_configured"
                for module in modules.values()
            ),
        },
        "modules": modules,
        "failures": failures,
        "warnings": warnings,
        "execution_policy": {
            "market_research": True,
            "paper_simulation": True,
            "broker_order_execution": False,
        },
    }

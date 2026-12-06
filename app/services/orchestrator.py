
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.services.market_data import get_market_data
from app.services.data_quality import inspect_candles
from app.services.multi_timeframe import get_multi_timeframe_analysis
from app.services.market_data import get_market_data_summary
from app.services.feed_monitor import get_latest_feed_status
from app.services.intelligence import run_market_analysis
from app.intelligence.confidence import calculate_evidence_score
from app.services.activity_log import record_activity
from app.services.research_jobs import ResearchJobCancelled


ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "storage" / "kitt.db"

SUPPORTED_SYMBOLS = {"EURUSD", "XAUUSD"}
SUPPORTED_TIMEFRAMES = {
    "M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"
}


def _connect():
    DB_PATH.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    conn = sqlite3.connect(
        str(DB_PATH),
        timeout=20,
    )

    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=20000")

    return conn


def initialise_orchestrator():
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS kitt_orchestration_runs (
                run_id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                completed_at TEXT,
                duration_ms INTEGER,
                report_json TEXT NOT NULL,
                errors_json TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_kitt_orchestration_symbol
            ON kitt_orchestration_runs(symbol, started_at)
        """)


def _safe_json(value: Any) -> str:
    return json.dumps(value, default=str, sort_keys=True)


def _save_run(
    run_id: str,
    symbol: str,
    timeframe: str,
    status: str,
    started_at: str,
    completed_at: str,
    duration_ms: int,
    report: dict,
    errors: list[str],
):
    initialise_orchestrator()

    with _connect() as conn:
        conn.execute("""
            INSERT INTO kitt_orchestration_runs (
                run_id, symbol, timeframe, status,
                started_at, completed_at, duration_ms,
                report_json, errors_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            run_id,
            symbol,
            timeframe,
            status,
            started_at,
            completed_at,
            duration_ms,
            _safe_json(report),
            _safe_json(errors),
        ))



def run_research_cycle(
    symbol: str,
    timeframe: str = "H1",
    limit: int = 300,
    source: str | None = None,
    cancel_check=None,
    progress_callback=None,
    artifact_callback=None,
) -> dict:
    symbol = symbol.upper()
    timeframe = timeframe.upper()

    if symbol not in SUPPORTED_SYMBOLS:
        raise ValueError("Unsupported instrument.")

    if timeframe not in SUPPORTED_TIMEFRAMES:
        raise ValueError("Unsupported timeframe.")

    limit = max(30, min(int(limit), 2000))

    run_id = str(uuid.uuid4())
    started = time.monotonic()
    started_at = datetime.now(timezone.utc).isoformat()

    # Record the start without allowing logging failures
    # to interrupt the research cycle.
    try:
        record_activity(
            category="RESEARCH",
            event="RESEARCH_CYCLE_STARTED",
            message="KITT started a market research cycle.",
            symbol=symbol,
            timeframe=timeframe,
            reference_id=run_id,
            details={
                "limit": limit,
                "source": source,
            },
        )
    except Exception:
        pass

    errors: list[str] = []
    report: dict[str, Any] = {
        "run_id": run_id,
        "symbol": symbol,
        "timeframe": timeframe,
        "status": "running",
        "modules": {},
    }

    completed_phases: list[str] = []
    phase_artifact_hashes: dict[str, str] = {}
    artifact_warnings: list[str] = []

    def _phase(name: str) -> None:
        if cancel_check is not None and cancel_check():
            raise ResearchJobCancelled(f"Research cycle cancelled before {name}.")
        if progress_callback is not None:
            progress_callback({"phase": name, "completed_phases": completed_phases[:],
                                "recovery_policy": "replay_from_start"})

    def _phase_done(name: str, payload: dict | None = None) -> None:
        completed_phases.append(name)
        if artifact_callback is not None and isinstance(payload, dict):
            from app.services.research_phase_artifacts import PHASE_DEPENDENCIES
            dependencies = PHASE_DEPENDENCIES.get(name, ())
            dependency_hashes = {
                dependency: phase_artifact_hashes[dependency]
                for dependency in dependencies
                if dependency in phase_artifact_hashes
            }
            if len(dependency_hashes) == len(dependencies):
                try:
                    saved = artifact_callback(name, payload, dependency_hashes)
                    if isinstance(saved, dict) and saved.get("payload_hash"):
                        phase_artifact_hashes[name] = saved["payload_hash"]
                except Exception as exc:
                    artifact_warnings.append(f"{name}: {str(exc)[:180]}")
            else:
                artifact_warnings.append(
                    f"{name}: required upstream phase artifact was unavailable"
                )
        if progress_callback is not None:
            progress_callback({"phase": name, "completed": True,
                               "completed_phases": completed_phases[:],
                               "artifact_saved": name in phase_artifact_hashes,
                               "recovery_policy": "replay_from_start"})

    # 1. Retrieve the requested candle dataset.
    _phase("market_data")
    candles = []

    try:
        candles = get_market_data(
            symbol=symbol,
            timeframe=timeframe,
            limit=limit,
        )

        if source:
            candles = [
                candle
                for candle in candles
                if candle.get("source") == source
            ]

        report["modules"]["market_data"] = {
            "status": "available" if candles else "unavailable",
            "candle_count": len(candles),
            "symbol": symbol,
            "timeframe": timeframe,
            "source": source,
        }

    except Exception as exc:
        errors.append(f"Market data: {str(exc)[:300]}")
        report["modules"]["market_data"] = {
            "status": "failed",
            "message": str(exc)[:300],
        }

    _phase_done("market_data", {"candles": candles, "symbol": symbol, "timeframe": timeframe, "source": source})

    # 2. Validate the dataset.
    _phase("data_quality")
    try:
        quality = inspect_candles(candles, timeframe)
        report["modules"]["data_quality"] = quality

    except Exception as exc:
        errors.append(f"Data quality: {str(exc)[:300]}")
        report["modules"]["data_quality"] = {
            "status": "failed",
            "message": str(exc)[:300],
        }

    _phase_done("data_quality", report["modules"].get("data_quality", {}))

    # 3. Run the existing intelligence engine.
    _phase("market_analysis")
    try:
        if not candles:
            raise ValueError("No stored candles are available.")

        analysis = run_market_analysis(
            symbol=symbol,
            timeframe=timeframe,
            limit=limit,
            source=source,
        )

        report["modules"]["market_analysis"] = {
            "status": "available",
            "result": analysis,
        }

    except Exception as exc:
        errors.append(f"Market analysis: {str(exc)[:300]}")
        report["modules"]["market_analysis"] = {
            "status": "failed",
            "message": str(exc)[:300],
        }

    _phase_done("market_analysis", report["modules"].get("market_analysis", {}))

    # 4. Compare higher and lower timeframes.
    _phase("multi_timeframe")
    try:
        mtf = get_multi_timeframe_analysis(
            symbol=symbol,
            timeframes=("H1", "H4", "D1"),
            limit=limit,
        )

        report["modules"]["multi_timeframe"] = mtf

    except Exception as exc:
        errors.append(f"Multi-timeframe: {str(exc)[:300]}")
        report["modules"]["multi_timeframe"] = {
            "status": "failed",
            "message": str(exc)[:300],
        }

    _phase_done("multi_timeframe", report["modules"].get("multi_timeframe", {}))

    # 5. Obtain the latest feed-monitor record.
    _phase("feed_status")
    try:
        feed_records = get_latest_feed_status(
            symbol=symbol,
            timeframe=timeframe,
        )

        report["modules"]["feed_status"] = {
            "status": "available" if feed_records else "unavailable",
            "records": feed_records,
        }

    except Exception as exc:
        errors.append(f"Feed monitor: {str(exc)[:300]}")
        report["modules"]["feed_status"] = {
            "status": "failed",
            "message": str(exc)[:300],
        }

    _phase_done("feed_status", report["modules"].get("feed_status", {}))

    # 6. Collect a summary of stored market datasets.
    _phase("dataset_summary")
    try:
        summary = get_market_data_summary()

        report["modules"]["dataset_summary"] = {
            "status": "available",
            "result": summary,
        }

    except Exception as exc:
        errors.append(f"Dataset summary: {str(exc)[:300]}")
        report["modules"]["dataset_summary"] = {
            "status": "failed",
            "message": str(exc)[:300],
        }

    _phase_done("dataset_summary", report["modules"].get("dataset_summary", {}))

    # 7. Calculate evidence coverage.
    _phase("evidence_assessment")
    quality_status = (
        report.get("modules", {})
        .get("data_quality", {})
        .get("status", "unknown")
    )

    agreement = (
        report.get("modules", {})
        .get("multi_timeframe", {})
        .get("agreement", "unknown")
    )

    try:
        evidence = calculate_evidence_score(
            timeframe_agreement=agreement,
            data_quality=quality_status,
        )

        report["modules"]["evidence_assessment"] = evidence

    except Exception as exc:
        errors.append(f"Evidence assessment: {str(exc)[:300]}")
        report["modules"]["evidence_assessment"] = {
            "status": "failed",
            "message": str(exc)[:300],
        }

    _phase_done("evidence_assessment", report["modules"].get("evidence_assessment", {}))

    _phase("finalize")

    # 8. Determine overall completion state.
    module_statuses = [
        value.get("status")
        for value in report["modules"].values()
        if isinstance(value, dict)
    ]

    successful = sum(
        1
        for value in module_statuses
        if value in {"available", "healthy", "warning"}
    )

    failed = sum(
        1
        for value in module_statuses
        if value == "failed"
    )

    if successful == 0:
        overall_status = "failed"
    elif failed:
        overall_status = "partial"
    else:
        overall_status = "completed"

    completed_at = datetime.now(timezone.utc).isoformat()
    duration_ms = int((time.monotonic() - started) * 1000)

    report["status"] = overall_status
    report["completed_at"] = completed_at
    report["duration_ms"] = duration_ms
    report["module_count"] = len(report["modules"])
    report["error_count"] = len(errors)
    report["errors"] = errors
    _phase_done("finalize", {
        "status": overall_status,
        "module_count": len(report["modules"]),
        "error_count": len(errors),
        "artifact_phases": sorted(phase_artifact_hashes),
    })
    report["recovery"] = {
        "checkpointing": "phase_artifacts",
        "policy": "replay_from_start",
        "resumable": False,
        "reason": "phase_consumers_not_integrated",
        "artifacts_saved": len(phase_artifact_hashes),
        "artifact_phases": sorted(phase_artifact_hashes),
        "artifact_warnings": artifact_warnings,
    }
    report["execution_policy"] = {
        "research_only": True,
        "broker_orders_enabled": False,
        "automatic_position_opening": False,
    }

    _save_run(
        run_id=run_id,
        symbol=symbol,
        timeframe=timeframe,
        status=overall_status,
        started_at=started_at,
        completed_at=completed_at,
        duration_ms=duration_ms,
        report=report,
        errors=errors,
    )

    # Record completion without affecting the saved research result.
    try:
        final_severity = {
            "completed": "SUCCESS",
            "partial": "WARNING",
            "failed": "ERROR",
        }.get(overall_status, "INFO")

        record_activity(
            category="RESEARCH",
            event="RESEARCH_CYCLE_FINISHED",
            severity=final_severity,
            message=(
                f"Research cycle finished with status: "
                f"{overall_status}."
            ),
            symbol=symbol,
            timeframe=timeframe,
            reference_id=run_id,
            details={
                "duration_ms": duration_ms,
                "module_count": len(report["modules"]),
                "error_count": len(errors),
                "source": source,
            },
        )

    except Exception:
        pass

    return report


def get_research_run(run_id: str):
    initialise_orchestrator()

    with _connect() as conn:
        row = conn.execute("""
            SELECT * FROM kitt_orchestration_runs
            WHERE run_id = ?
        """, (run_id,)).fetchone()

    if not row:
        return None

    result = dict(row)
    result["report"] = json.loads(result.pop("report_json"))
    result["errors"] = json.loads(result.pop("errors_json"))
    return result


def list_research_runs(
    symbol: str | None = None,
    limit: int = 50,
):
    initialise_orchestrator()
    limit = max(1, min(int(limit), 200))

    with _connect() as conn:
        if symbol:
            rows = conn.execute("""
                SELECT run_id, symbol, timeframe, status,
                       started_at, completed_at, duration_ms
                FROM kitt_orchestration_runs
                WHERE symbol = ?
                ORDER BY started_at DESC
                LIMIT ?
            """, (symbol.upper(), limit)).fetchall()
        else:
            rows = conn.execute("""
                SELECT run_id, symbol, timeframe, status,
                       started_at, completed_at, duration_ms
                FROM kitt_orchestration_runs
                ORDER BY started_at DESC
                LIMIT ?
            """, (limit,)).fetchall()

    return [dict(row) for row in rows]

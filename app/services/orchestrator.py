
from __future__ import annotations

import hashlib
import json
import re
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
from app.services.research_audit import append_research_audit_event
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




def _valid_phase_artifact_payload(phase: str, payload: dict) -> bool:
    """Reject structurally incomplete cached phase outputs before reuse."""
    if not isinstance(payload, dict):
        return False
    if phase == "market_data":
        return (
            isinstance(payload.get("candles"), list)
            and isinstance(payload.get("symbol"), str)
            and isinstance(payload.get("timeframe"), str)
            and ("source" in payload)
        )
    if phase == "data_quality":
        return payload.get("status") in {
            "healthy", "warning", "failed", "invalid_timeframe",
        }
    if phase == "market_analysis":
        return (
            payload.get("status") == "failed" and isinstance(payload.get("message"), str)
        ) or (
            payload.get("status") == "available" and isinstance(payload.get("result"), dict)
        )
    if phase == "multi_timeframe":
        return (
            isinstance(payload.get("agreement"), str)
            or (payload.get("status") == "failed" and isinstance(payload.get("message"), str))
        )
    if phase == "feed_status":
        return (
            payload.get("status") in {"available", "unavailable"}
            and isinstance(payload.get("records"), list)
        ) or (
            payload.get("status") == "failed" and isinstance(payload.get("message"), str)
        )
    if phase == "dataset_summary":
        return (
            payload.get("status") == "available" and isinstance(payload.get("result"), dict)
        ) or (
            payload.get("status") == "failed" and isinstance(payload.get("message"), str)
        )
    if phase == "evidence_assessment":
        return (
            payload.get("score_type") == "research_evidence_score"
            and isinstance(payload.get("components"), dict)
        ) or (
            payload.get("status") == "failed" and isinstance(payload.get("message"), str)
        )
    return False


def run_research_cycle(
    symbol: str,
    timeframe: str = "H1",
    limit: int = 300,
    source: str | None = None,
    cancel_check=None,
    progress_callback=None,
    artifact_callback=None,
    artifact_loader=None,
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
    reused_phases: set[str] = set()

    def _phase(name: str) -> None:
        if cancel_check is not None and cancel_check():
            raise ResearchJobCancelled(f"Research cycle cancelled before {name}.")
        if progress_callback is not None:
            progress_callback({"phase": name, "completed_phases": completed_phases[:],
                                "recovery_policy": "verified_phase_reuse_with_replay_fallback"})

    def _load_phase_artifact(name: str) -> dict | None:
        if artifact_loader is None:
            return None
        from app.services.research_phase_artifacts import PHASE_DEPENDENCIES
        dependencies = PHASE_DEPENDENCIES.get(name, ())
        if any(dependency not in phase_artifact_hashes for dependency in dependencies):
            return None
        dependency_hashes = {
            dependency: phase_artifact_hashes[dependency]
            for dependency in dependencies
        }
        try:
            loaded = artifact_loader(name, dependency_hashes)
        except Exception as exc:
            artifact_warnings.append(f"{name}: artifact load failed: {str(exc)[:160]}")
            return None
        if (
            not isinstance(loaded, dict)
            or loaded.get("verified") is not True
            or loaded.get("reusable") is not True
            or not isinstance(loaded.get("payload"), dict)
        ):
            artifact_warnings.append(f"{name}: loader returned an unverified or non-reusable artifact")
            return None
        payload_hash = loaded.get("payload_hash")
        if not isinstance(payload_hash, str) or re.fullmatch(r"[0-9a-f]{64}", payload_hash) is None:
            artifact_warnings.append(f"{name}: loader returned an invalid artifact hash")
            return None
        if not _valid_phase_artifact_payload(name, loaded["payload"]):
            artifact_warnings.append(f"{name}: cached artifact payload failed phase validation")
            return None
        phase_artifact_hashes[name] = payload_hash
        reused_phases.add(name)
        return loaded["payload"]

    def _phase_done(name: str, payload: dict | None = None) -> None:
        completed_phases.append(name)
        if artifact_callback is not None and name not in reused_phases and isinstance(payload, dict):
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
                    saved_hash = saved.get("payload_hash") if isinstance(saved, dict) else None
                    if isinstance(saved_hash, str) and re.fullmatch(r"[0-9a-f]{64}", saved_hash):
                        phase_artifact_hashes[name] = saved_hash
                    else:
                        artifact_warnings.append(f"{name}: artifact was not persisted with a valid hash")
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
                               "artifact_reused": name in reused_phases,
                               "recovery_policy": "verified_phase_reuse_with_replay_fallback"})

    # 1. Retrieve the requested candle dataset.
    _phase("market_data")
    candles = []
    cached = _load_phase_artifact("market_data")
    if (
        cached is not None
        and isinstance(cached.get("candles"), list)
        and cached.get("symbol") == symbol
        and cached.get("timeframe") == timeframe
        and cached.get("source") == source
    ):
        candles = cached["candles"]
        report["modules"]["market_data"] = {
            "status": "available" if candles else "unavailable",
            "candle_count": len(candles), "symbol": symbol,
            "timeframe": timeframe, "source": source,
        }
    else:
        if cached is not None:
            reused_phases.discard("market_data")
            phase_artifact_hashes.pop("market_data", None)
            artifact_warnings.append("market_data: cached candle payload had an invalid shape")
        try:
            candles = get_market_data(
                symbol=symbol,
                timeframe=timeframe,
                limit=limit,
                source=source,
            )
            report["modules"]["market_data"] = {
                "status": "available" if candles else "unavailable",
                "candle_count": len(candles), "symbol": symbol,
                "timeframe": timeframe, "source": source,
            }
        except Exception as exc:
            errors.append(f"Market data: {str(exc)[:300]}")
            report["modules"]["market_data"] = {"status": "failed", "message": str(exc)[:300]}
    _phase_done("market_data", {"candles": candles, "symbol": symbol, "timeframe": timeframe, "source": source})

    _phase("data_quality")
    cached = _load_phase_artifact("data_quality")
    if cached is not None:
        report["modules"]["data_quality"] = cached
    else:
        try:
            quality = inspect_candles(candles, timeframe)
            report["modules"]["data_quality"] = quality
        except Exception as exc:
            errors.append(f"Data quality: {str(exc)[:300]}")
            report["modules"]["data_quality"] = {"status": "failed", "message": str(exc)[:300]}
    _phase_done("data_quality", report["modules"].get("data_quality", {}))

    _phase("market_analysis")
    cached = _load_phase_artifact("market_analysis")
    if cached is not None:
        report["modules"]["market_analysis"] = cached
    else:
        try:
            if not candles:
                raise ValueError("No stored candles are available.")
            analysis = run_market_analysis(
                symbol=symbol, timeframe=timeframe, limit=limit, source=source,
            )
            report["modules"]["market_analysis"] = {"status": "available", "result": analysis}
        except Exception as exc:
            errors.append(f"Market analysis: {str(exc)[:300]}")
            report["modules"]["market_analysis"] = {"status": "failed", "message": str(exc)[:300]}
    _phase_done("market_analysis", report["modules"].get("market_analysis", {}))

    _phase("multi_timeframe")
    cached = _load_phase_artifact("multi_timeframe")
    if cached is not None:
        report["modules"]["multi_timeframe"] = cached
    else:
        try:
            mtf = get_multi_timeframe_analysis(
                symbol=symbol,
                timeframes=("H1", "H4", "D1"),
                limit=limit,
                source=source,
            )
            report["modules"]["multi_timeframe"] = mtf
        except Exception as exc:
            errors.append(f"Multi-timeframe: {str(exc)[:300]}")
            report["modules"]["multi_timeframe"] = {"status": "failed", "message": str(exc)[:300]}
    _phase_done("multi_timeframe", report["modules"].get("multi_timeframe", {}))

    _phase("feed_status")
    cached = _load_phase_artifact("feed_status")
    if cached is not None:
        report["modules"]["feed_status"] = cached
    else:
        try:
            feed_records = get_latest_feed_status(symbol=symbol, timeframe=timeframe)
            report["modules"]["feed_status"] = {
                "status": "available" if feed_records else "unavailable",
                "records": feed_records,
            }
        except Exception as exc:
            errors.append(f"Feed monitor: {str(exc)[:300]}")
            report["modules"]["feed_status"] = {"status": "failed", "message": str(exc)[:300]}
    _phase_done("feed_status", report["modules"].get("feed_status", {}))

    _phase("dataset_summary")
    cached = _load_phase_artifact("dataset_summary")
    if cached is not None:
        report["modules"]["dataset_summary"] = cached
    else:
        try:
            summary = get_market_data_summary()
            report["modules"]["dataset_summary"] = {"status": "available", "result": summary}
        except Exception as exc:
            errors.append(f"Dataset summary: {str(exc)[:300]}")
            report["modules"]["dataset_summary"] = {"status": "failed", "message": str(exc)[:300]}
    _phase_done("dataset_summary", report["modules"].get("dataset_summary", {}))

    _phase("evidence_assessment")
    cached = _load_phase_artifact("evidence_assessment")
    if cached is not None:
        report["modules"]["evidence_assessment"] = cached
    else:
        quality_status = (
            report.get("modules", {}).get("data_quality", {}).get("status", "unknown")
        )
        agreement = (
            report.get("modules", {}).get("multi_timeframe", {}).get("agreement", "unknown")
        )
        try:
            evidence = calculate_evidence_score(
                timeframe_agreement=agreement, data_quality=quality_status,
            )
            report["modules"]["evidence_assessment"] = evidence
        except Exception as exc:
            errors.append(f"Evidence assessment: {str(exc)[:300]}")
            report["modules"]["evidence_assessment"] = {"status": "failed", "message": str(exc)[:300]}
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
        "policy": "verified_phase_reuse_with_replay_fallback",
        "resumable": bool(reused_phases),
        "reason": (
            "verified_prior_phase_artifacts_reused"
            if reused_phases else "no_compatible_prior_artifacts"
        ),
        "artifacts_saved": len(phase_artifact_hashes) - len(reused_phases),
        "artifacts_reused": sorted(reused_phases),
        "artifact_phases": sorted(phase_artifact_hashes),
        "artifact_warnings": artifact_warnings,
    }
    report["execution_policy"] = {
        "research_only": True,
        "broker_orders_enabled": False,
        "automatic_position_opening": False,
    }

    # Bind the completed report to the append-only research audit chain.
    # Hash the report before attaching its audit receipt to avoid recursion.
    report_hash = hashlib.sha256(_safe_json(report).encode("utf-8")).hexdigest()
    audit = {"recorded": False, "event_hash": None, "report_sha256": report_hash, "error": None}
    try:
        receipt = append_research_audit_event(
            "research_run",
            run_id,
            "completed",
            {
                "report_sha256": report_hash,
                "symbol": symbol,
                "timeframe": timeframe,
                "status": overall_status,
                "module_count": len(report["modules"]),
                "error_count": len(errors),
                "duration_ms": duration_ms,
            },
        )
        audit.update({"recorded": True, "event_hash": receipt.get("event_hash")})
    except Exception as exc:
        audit["error"] = str(exc)[:200]
    report["audit"] = audit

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

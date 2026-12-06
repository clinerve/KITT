from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from app.intelligence.confidence import calculate_evidence_score
from app.intelligence.structure import classify_structure, detect_swing_points
from app.services.market_snapshot import build_market_snapshot
from app.services.multi_timeframe import get_multi_timeframe_analysis
from app.services.market_data import get_market_data
from app.services.activity_log import record_activity
from app.services.research_history import persist_research_cycle


SUPPORTED_SYMBOLS = {"EURUSD", "XAUUSD"}

SUPPORTED_TIMEFRAMES = {
    "M1", "M5", "M15", "M30",
    "H1", "H4", "D1", "W1",
}


def _normalise_timeframes(
    base_timeframe: str,
    requested: list[str] | tuple[str, ...] | None,
) -> tuple[str, ...]:
    values = [base_timeframe.upper()]

    if requested:
        values.extend(
            str(value).strip().upper()
            for value in requested
            if str(value).strip()
        )
    else:
        values.extend(["H1", "H4", "D1"])

    result = tuple(dict.fromkeys(values))

    if len(result) > 5:
        raise ValueError(
            "A research cycle supports at most five timeframes."
        )

    if any(
        value not in SUPPORTED_TIMEFRAMES
        for value in result
    ):
        raise ValueError(
            "One or more research timeframes are unsupported."
        )

    return result


def _momentum_direction(value: str | None) -> str:
    normalised = str(value or "").strip().lower()
    return {
        "positive": "bullish", "negative": "bearish", "flat": "neutral",
        "bullish": "bullish", "bearish": "bearish", "neutral": "neutral",
    }.get(normalised, "unknown")


def _context_agreement(multi_timeframe: dict, primary_timeframe: str) -> str:
    results = multi_timeframe.get("results") or {}
    directions = [
        str(result.get("direction", "unknown")).lower()
        for name, result in results.items()
        if str(name).upper() != primary_timeframe.upper()
        and result.get("status") == "available"
        and result.get("direction") in {"bullish", "bearish", "neutral"}
    ]
    if not directions:
        return "unknown"
    if all(value == "bullish" for value in directions):
        return "bullish"
    if all(value == "bearish" for value in directions):
        return "bearish"
    if all(value == "neutral" for value in directions):
        return "neutral"
    return "mixed"


def _market_structure(candles: list[dict], window: int = 3) -> dict:
    try:
        swings = detect_swing_points(candles, window=window)
        classification = classify_structure(swings)
        return {
            **classification,
            "swing_points": swings,
        }
    except (TypeError, ValueError, KeyError) as exc:
        return {
            "status": "invalid_data",
            "classification": "unknown",
            "direction": "unknown",
            "error": str(exc)[:200],
            "swing_points": {
                "status": "invalid_data",
                "window": window,
                "swing_highs": [],
                "swing_lows": [],
            },
        }


def run_research_cycle(
    symbol: str,
    timeframe: str,
    limit: int = 300,
    timeframes: list[str] | tuple[str, ...] | None = None,
) -> dict:
    symbol = str(symbol).strip().upper()
    timeframe = str(timeframe).strip().upper()

    if symbol not in SUPPORTED_SYMBOLS:
        raise ValueError("Unsupported research instrument.")

    if timeframe not in SUPPORTED_TIMEFRAMES:
        raise ValueError("Unsupported research timeframe.")

    limit = max(30, min(int(limit), 2000))

    selected_timeframes = _normalise_timeframes(
        timeframe,
        timeframes,
    )

    cycle_id = uuid4().hex
    generated_at = datetime.now(timezone.utc).isoformat()

    snapshot = build_market_snapshot(
        symbol=symbol,
        timeframe=timeframe,
        limit=limit,
    )

    multi_timeframe = get_multi_timeframe_analysis(
        symbol=symbol,
        timeframes=selected_timeframes,
        limit=limit,
    )

    quality = snapshot.get("quality") or {}
    snapshot_status = snapshot.get("snapshot_status", "unknown")

    agreement = multi_timeframe.get("agreement", "unknown")
    if agreement not in {"bullish", "bearish", "neutral"}:
        agreement = "unknown"

    if snapshot_status == "available":
        data_quality = (
            "healthy"
            if quality.get("status") == "healthy"
            else "good"
            if quality.get("status") == "warning" and not quality.get("errors")
            else "poor"
        )
    elif snapshot_status in {"invalid", "stale"}:
        data_quality = "poor"
    else:
        data_quality = "unknown"

    timeframe_results = multi_timeframe.get("results") or {}
    primary_result = timeframe_results.get(timeframe, {})
    primary_trend = (
        primary_result.get("direction", "unknown")
        if primary_result.get("status") == "available"
        else "unknown"
    )
    primary_momentum = (
        _momentum_direction(primary_result.get("momentum"))
        if primary_result.get("status") == "available"
        else "unknown"
    )
    context_agreement = _context_agreement(multi_timeframe, timeframe)

    structure = {"status": "unavailable", "classification": "unknown", "direction": "unknown"}
    if snapshot_status == "available":
        primary_candles = get_market_data(
            symbol=symbol,
            timeframe=timeframe,
            limit=limit,
        )
        structure = _market_structure(primary_candles)

    structure_direction = structure.get("direction", "unknown")
    evidence = calculate_evidence_score(
        trend=primary_trend,
        structure=structure_direction,
        momentum=primary_momentum,
        volatility="unknown",
        timeframe_agreement=context_agreement,
        data_quality=data_quality,
    )

    if snapshot_status == "available":
        cycle_status = (
            "completed"
            if multi_timeframe.get("status") == "available"
            else "completed_with_gaps"
        )
    elif snapshot_status == "unavailable":
        cycle_status = "no_market_data"
    else:
        cycle_status = "completed_with_warnings"

    audit = {"recorded": False, "event_id": None, "error": None}
    severity = "INFO" if cycle_status == "completed" else "WARNING"

    try:
        event_id = record_activity(
            category="RESEARCH",
            event="RESEARCH_CYCLE_COMPLETED",
            severity=severity,
            symbol=symbol,
            timeframe=timeframe,
            reference_id=cycle_id,
            message=f"Research cycle {cycle_status} for {symbol} {timeframe}.",
            details={
                "cycle_id": cycle_id,
                "cycle_status": cycle_status,
                "snapshot_status": snapshot_status,
                "timeframes": list(selected_timeframes),
                "evidence_score": evidence.get("score"),
                "structure_direction": structure_direction,
            },
        )
        audit["recorded"] = True
        audit["event_id"] = event_id
    except Exception as exc:
        audit["error"] = str(exc)[:200]

    report = {
        "cycle_id": cycle_id,
        "status": cycle_status,
        "symbol": symbol,
        "timeframe": timeframe,
        "requested_limit": limit,
        "timeframes": list(selected_timeframes),
        "generated_at": generated_at,
        "snapshot": snapshot,
        "multi_timeframe": multi_timeframe,
        "structure": structure,
        "evidence": evidence,
        "evidence_inputs": {
            "primary_trend": primary_trend,
            "primary_momentum": primary_momentum,
            "structure": structure_direction,
            "context_timeframe_agreement": context_agreement,
            "data_quality": data_quality,
            "unmeasured_components": ["volatility"],
        },
        "audit": audit,
        "interpretation": {
            "setup_created": False,
            "automatic_execution": False,
            "note": (
                "This cycle produces descriptive research evidence only. "
                "Structure labels are confirmed historical pivots, not predictions. "
                "An evidence score is not a win probability, forecast accuracy, "
                "or guarantee of performance."
            ),
        },
    }
    persistence = {"persisted": False, "cycle_id": cycle_id, "error": None}
    try:
        persistence.update(persist_research_cycle(report))
    except Exception as exc:
        persistence["error"] = str(exc)[:200]
    report["persistence"] = persistence
    return report

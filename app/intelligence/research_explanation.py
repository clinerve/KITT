from __future__ import annotations

from typing import Any


_DIRECTION_LABELS = {
    "bullish": "bullish", "bearish": "bearish", "neutral": "neutral",
    "mixed": "mixed", "unknown": "unavailable", "unavailable": "unavailable",
}


def _label(value: Any) -> str:
    text = str(value or "unknown").strip().lower()
    return _DIRECTION_LABELS.get(text, text.replace("_", " "))


def build_research_explanation(report: dict) -> dict:
    """Build deterministic, auditable prose from measured report fields only."""
    if not isinstance(report, dict):
        raise ValueError("A research report object is required.")

    symbol = str(report.get("symbol") or "Unknown instrument")
    timeframe = str(report.get("timeframe") or "unknown timeframe")
    inputs = report.get("evidence_inputs") or {}
    evidence = report.get("evidence") or {}
    multi = report.get("multi_timeframe") or {}
    summary = multi.get("intelligence_summary") or {}
    structure = report.get("structure") or {}
    regime = report.get("market_regime") or {}
    snapshot = report.get("snapshot") or {}
    findings: list[dict[str, str]] = []
    limitations: list[str] = []

    trend = _label(inputs.get("primary_trend"))
    momentum = _label(inputs.get("primary_momentum"))
    structure_direction = _label(inputs.get("structure"))
    volatility = _label(inputs.get("volatility"))
    context = _label(inputs.get("context_timeframe_agreement"))

    if trend != "unavailable":
        findings.append({
            "title": f"{timeframe} trend: {trend}",
            "detail": "Direction comes from the primary timeframe moving-average comparison.",
        })
    else:
        limitations.append("Primary timeframe trend could not be measured from available candles.")

    if momentum != "unavailable":
        findings.append({
            "title": f"Primary momentum: {momentum}",
            "detail": "Momentum describes the recent close-to-close change used by timeframe analysis.",
        })
    else:
        limitations.append("Primary momentum was unavailable.")

    if structure.get("status") == "ready":
        findings.append({
            "title": f"Market structure: {str(structure.get('classification', 'unclassified')).replace('_', ' ')}",
            "detail": f"Structure direction is {structure_direction}; it uses the two most recent confirmed swing highs and lows.",
        })
    else:
        limitations.append(
            f"Market structure is {str(structure.get('status', 'unavailable')).replace('_', ' ')}; "
            "there were not enough valid confirmed swings or usable candles."
        )

    if regime.get("status") == "ready":
        findings.append({
            "title": f"Market regime: {str(regime.get('regime', 'unknown')).replace('_', ' ')}",
            "detail": f"Volatility is {volatility}; regime uses ATR relative to its historical baseline and EMA separation normalised by ATR.",
        })
    else:
        limitations.append("Volatility and market regime were not classified because required indicator history was unavailable or invalid.")

    if context != "unavailable":
        findings.append({
            "title": f"Higher-timeframe context: {context}",
            "detail": "The primary timeframe is excluded from this context comparison.",
        })
    else:
        limitations.append("No valid higher-timeframe context observations were available.")

    trend_agreement = summary.get("trend_agreement", multi.get("agreement", "unavailable"))
    coverage = summary.get("coverage") or {}
    requested = coverage.get("requested", multi.get("timeframes_requested", 0))
    trend_coverage = coverage.get("trend", multi.get("timeframes_available", 0))
    findings.append({
        "title": f"Timeframe coverage: {trend_coverage} of {requested} trend measurements",
        "detail": f"Cross-timeframe trend agreement is {_label(trend_agreement)}. Unavailable timeframes are excluded rather than treated as neutral.",
    })

    conflicts = summary.get("conflicts") or []
    for conflict in conflicts:
        findings.append({
            "title": f"Evidence conflict on {conflict.get('timeframe', 'unknown timeframe')}",
            "detail": (
                f"Trend is {_label(conflict.get('trend'))}, while confirmed structure is "
                f"{_label(conflict.get('structure'))}. The disagreement is retained, not forced into a single direction."
            ),
        })

    integrity = report.get("data_integrity") or snapshot.get("data_integrity") or snapshot.get("quality") or {}
    integrity_score = integrity.get("quality_score")
    if integrity_score is not None:
        findings.append({
            "title": f"Data integrity score: {integrity_score}/100",
            "detail": (
                f"Integrity status is {integrity.get('status', 'unknown')}; "
                f"{integrity.get('duplicate_count', 0)} duplicates, "
                f"{integrity.get('possible_gap_count', 0)} possible gaps, and "
                f"{integrity.get('malformed_count', 0)} malformed rows were detected."
            ),
        })
    if integrity.get("warnings"):
        limitations.extend(str(value) for value in integrity.get("warnings", [])[:10])
    if integrity.get("errors"):
        limitations.append(str(len(integrity.get("errors", []))) + " data integrity error(s) were detected.")

    if snapshot.get("snapshot_status") != "available":
        limitations.append(
            f"Market snapshot status is {snapshot.get('snapshot_status', 'unknown')}; "
            "interpret remaining report fields with caution."
        )

    score = evidence.get("score")
    label = str(evidence.get("label") or "unclassified").replace("_", " ")
    if score is None:
        score_text = "No evidence score was calculated because measured coverage was insufficient."
    else:
        score_text = (
            f"The research evidence score is {score}/100 ({label}) with "
            f"{evidence.get('coverage_percent', 0)}% component coverage."
        )

    if not findings:
        summary_text = f"No reliable analytical conclusions could be produced for {symbol} {timeframe}."
    else:
        summary_text = (
            f"For {symbol} on {timeframe}, the measured picture is: trend {trend}, "
            f"momentum {momentum}, structure {structure_direction}, volatility {volatility}, "
            f"and higher-timeframe context {context}. {score_text}"
        )

    return {
        "version": "1.0.0",
        "summary": summary_text,
        "findings": findings,
        "limitations": list(dict.fromkeys(limitations)),
        "disagreements_count": len(conflicts),
        "data_quality": inputs.get("data_quality", "unknown"),
        "disclaimer": (
            "This explanation restates measured historical evidence. The score is not a "
            "probability, prediction, setup recommendation, or guarantee of future performance."
        ),
    }

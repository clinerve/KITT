from __future__ import annotations

from typing import Any

from app.intelligence.regime import analyse_market_regime
from app.intelligence.structure import classify_structure, detect_swing_points


def _number(value: Any) -> float | None:
    try:
        result = float(value)
        return result if result == result and abs(result) != float("inf") else None
    except (TypeError, ValueError, OverflowError):
        return None


def analyse_timeframe(candles: list[dict]) -> dict:
    if not isinstance(candles, list):
        return {
            "status": "invalid_data",
            "direction": "unavailable",
            "reason": "Candle data must be a list.",
        }
    if len(candles) < 30:
        return {
            "status": "insufficient_data",
            "candles": len(candles),
            "direction": "unavailable",
            "reason": "At least 30 candles are required.",
        }

    closes = [_number(row.get("close")) if isinstance(row, dict) else None for row in candles]
    if any(value is None for value in closes):
        return {
            "status": "invalid_data",
            "direction": "unavailable",
            "reason": "One or more closing prices are invalid.",
        }

    values = [float(value) for value in closes]
    fast = sum(values[-9:]) / 9
    slow = sum(values[-21:]) / 21
    previous_fast = sum(values[-10:-1]) / 9
    previous_slow = sum(values[-22:-1]) / 21

    if fast > slow and previous_fast >= previous_slow:
        direction = "bullish"
    elif fast < slow and previous_fast <= previous_slow:
        direction = "bearish"
    else:
        direction = "neutral"

    change = values[-1] - values[-6]
    momentum = "positive" if change > 0 else "negative" if change < 0 else "flat"

    return {
        "status": "available",
        "candles": len(candles),
        "direction": direction,
        "momentum": momentum,
        "last_close": values[-1],
        "fast_average": round(fast, 8),
        "slow_average": round(slow, 8),
        "average_gap": round(fast - slow, 8),
    }


def _safe_structure(candles: list[dict]) -> dict:
    try:
        swings = detect_swing_points(candles, window=3)
        return {
            **classify_structure(swings),
            "swing_points": swings,
        }
    except (TypeError, ValueError, KeyError) as exc:
        return {
            "status": "invalid_data",
            "classification": "unknown",
            "direction": "unknown",
            "reason": str(exc)[:160],
        }


def _safe_regime(candles: list[dict]) -> dict:
    try:
        return analyse_market_regime(candles)
    except (TypeError, ValueError, KeyError) as exc:
        return {
            "status": "invalid_data",
            "regime": "unknown",
            "volatility": "unknown",
            "reason": str(exc)[:160],
        }


def _agreement(results: dict, field: str, allowed: set[str]) -> str:
    values = [
        item.get(field)
        for item in results.values()
        if item.get("status") == "available"
        and item.get(field) in allowed
    ]
    if not values:
        return "unavailable"
    if all(value == values[0] for value in values):
        return values[0]
    return "mixed"


def _distribution(results: dict, nested: str, field: str) -> dict:
    counts: dict[str, int] = {}
    for item in results.values():
        detail = item.get(nested) or {}
        value = detail.get(field, "unknown")
        if detail.get("status") == "ready" and value not in {None, "unknown"}:
            counts[value] = counts.get(value, 0) + 1
    return counts


def analyse_multi_timeframe(
    market_data: dict[str, list[dict]],
    timeframes: tuple[str, ...] = ("H1", "H4", "D1"),
) -> dict:
    results = {}
    for timeframe in timeframes:
        candles = market_data.get(timeframe, [])
        trend = analyse_timeframe(candles)
        structure = _safe_structure(candles)
        regime = _safe_regime(candles)
        results[timeframe] = {
            **trend,
            "structure": structure,
            "market_regime": regime,
        }

    available = [
        result["direction"]
        for result in results.values()
        if result["status"] == "available"
    ]

    if not available:
        trend_agreement = "unavailable"
    elif all(value == "bullish" for value in available):
        trend_agreement = "bullish"
    elif all(value == "bearish" for value in available):
        trend_agreement = "bearish"
    elif all(value == "neutral" for value in available):
        trend_agreement = "neutral"
    else:
        trend_agreement = "mixed"

    structure_results = {
        name: item["structure"] for name, item in results.items()
    }
    structure_directions = [
        item.get("direction")
        for item in structure_results.values()
        if item.get("status") == "ready"
        and item.get("direction") in {"bullish", "bearish", "neutral"}
    ]
    if not structure_directions:
        structure_agreement = "unavailable"
    elif all(value == structure_directions[0] for value in structure_directions):
        structure_agreement = structure_directions[0]
    else:
        structure_agreement = "mixed"

    conflicts = []
    for name, item in results.items():
        trend_direction = item.get("direction")
        structure_direction = (item.get("structure") or {}).get("direction")
        if (
            item.get("status") == "available"
            and (item.get("structure") or {}).get("status") == "ready"
            and trend_direction in {"bullish", "bearish"}
            and structure_direction in {"bullish", "bearish"}
            and trend_direction != structure_direction
        ):
            conflicts.append({
                "timeframe": name,
                "type": "trend_structure_conflict",
                "trend": trend_direction,
                "structure": structure_direction,
            })

    trend_counts = {
        direction: sum(
            1 for value in available if value == direction
        )
        for direction in ("bullish", "bearish", "neutral")
    }
    regime_counts = _distribution(results, "market_regime", "regime")
    volatility_counts = _distribution(results, "market_regime", "volatility")

    regime_values = list(regime_counts)
    regime_agreement = (
        "unavailable" if not regime_values
        else regime_values[0] if len(regime_values) == 1
        else "mixed"
    )
    volatility_values = list(volatility_counts)
    volatility_agreement = (
        "unavailable" if not volatility_values
        else volatility_values[0] if len(volatility_values) == 1
        else "mixed"
    )

    ready_structure = sum(
        1 for item in structure_results.values()
        if item.get("status") == "ready"
    )
    ready_regime = sum(
        1 for item in results.values()
        if (item.get("market_regime") or {}).get("status") == "ready"
    )

    return {
        "status": "available" if available else "insufficient_data",
        "agreement": trend_agreement,
        "timeframes_available": len(available),
        "timeframes_requested": len(timeframes),
        "results": results,
        "intelligence_summary": {
            "trend_agreement": trend_agreement,
            "trend_counts": trend_counts,
            "structure_agreement": structure_agreement,
            "structure_timeframes_available": ready_structure,
            "regime_agreement": regime_agreement,
            "regime_distribution": regime_counts,
            "volatility_agreement": volatility_agreement,
            "volatility_distribution": volatility_counts,
            "regime_timeframes_available": ready_regime,
            "conflicts": conflicts,
            "coverage": {
                "trend": len(available),
                "structure": ready_structure,
                "regime": ready_regime,
                "requested": len(timeframes),
            },
        },
        "method": (
            "Per-timeframe moving-average direction, confirmed swing structure, "
            "and ATR/EMA regime classification. Cross-timeframe summaries count "
            "only measurements marked available."
        ),
        "note": (
            "Agreement and conflict summaries describe historical observations. "
            "They are not forecasts, probabilities, or trade instructions."
        ),
    }

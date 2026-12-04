
from __future__ import annotations

from typing import Any


def _number(value: Any) -> float | None:
    try:
        result = float(value)
        return result if result == result and abs(result) != float("inf") else None
    except (TypeError, ValueError):
        return None


def analyse_timeframe(candles: list[dict]) -> dict:
    if len(candles) < 30:
        return {
            "status": "insufficient_data",
            "candles": len(candles),
            "direction": "unavailable",
            "reason": "At least 30 candles are required.",
        }

    closes = [_number(row.get("close")) for row in candles]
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


def analyse_multi_timeframe(
    market_data: dict[str, list[dict]],
    timeframes: tuple[str, ...] = ("H1", "H4", "D1"),
) -> dict:
    results = {
        timeframe: analyse_timeframe(market_data.get(timeframe, []))
        for timeframe in timeframes
    }

    available = [
        result["direction"]
        for result in results.values()
        if result["status"] == "available"
    ]

    if not available:
        agreement = "unavailable"
    elif all(value == "bullish" for value in available):
        agreement = "bullish"
    elif all(value == "bearish" for value in available):
        agreement = "bearish"
    elif all(value == "neutral" for value in available):
        agreement = "neutral"
    else:
        agreement = "mixed"

    return {
        "status": "available" if available else "insufficient_data",
        "agreement": agreement,
        "timeframes_available": len(available),
        "timeframes_requested": len(timeframes),
        "results": results,
        "method": "EMA-style simple moving-average comparison",
        "note": "Directional agreement is descriptive research, not a probability of success.",
    }

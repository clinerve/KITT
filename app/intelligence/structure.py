from __future__ import annotations

from datetime import datetime
from math import isfinite
from typing import Any


def _timestamp_key(value: Any) -> float | str | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if isfinite(number) else None
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(
            text.replace("Z", "+00:00")
        ).timestamp()
    except ValueError:
        try:
            number = float(text)
            return number if isfinite(number) else None
        except ValueError:
            return None


def _validated_prices(candles: list[dict]) -> tuple[list[float], list[float]]:
    highs: list[float] = []
    lows: list[float] = []
    previous_timestamp: float | str | None = None

    for index, candle in enumerate(candles):
        if not isinstance(candle, dict):
            raise ValueError(f"Candle {index} must be an object.")

        timestamp = _timestamp_key(candle.get("timestamp"))
        if timestamp is None:
            raise ValueError(f"Candle {index} has an invalid timestamp.")
        if previous_timestamp is not None and timestamp <= previous_timestamp:
            raise ValueError("Candle timestamps must be strictly increasing.")
        previous_timestamp = timestamp

        try:
            open_price = float(candle["open"])
            high = float(candle["high"])
            low = float(candle["low"])
            close = float(candle["close"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Candle {index} has invalid OHLC values.") from exc

        if not all(isfinite(value) for value in (open_price, high, low, close)):
            raise ValueError(f"Candle {index} contains non-finite OHLC values.")
        if high < max(open_price, close, low) or low > min(open_price, close, high):
            raise ValueError(f"Candle {index} has inconsistent OHLC bounds.")

        highs.append(high)
        lows.append(low)

    return highs, lows


def detect_swing_points(candles: list[dict], window: int = 3) -> dict:
    """Detect pivots only after the required right-side candles exist."""
    if not isinstance(window, int) or isinstance(window, bool) or window < 1:
        raise ValueError("Window must be a positive integer.")

    if not isinstance(candles, list):
        raise ValueError("Candles must be supplied as a list.")

    if len(candles) < (window * 2 + 1):
        return {
            "status": "insufficient_data",
            "window": window,
            "candles": len(candles),
            "swing_highs": [],
            "swing_lows": [],
        }

    highs, lows = _validated_prices(candles)
    swing_highs = []
    swing_lows = []

    for index in range(window, len(candles) - window):
        right_edge = index + window
        current_high = highs[index]
        current_low = lows[index]

        if (
            current_high > max(highs[index - window:index])
            and current_high > max(highs[index + 1:right_edge + 1])
        ):
            swing_highs.append({
                "index": index,
                "timestamp": candles[index]["timestamp"],
                "price": current_high,
                "confirmation_index": right_edge,
                "confirmation_timestamp": candles[right_edge]["timestamp"],
                "window": window,
            })

        if (
            current_low < min(lows[index - window:index])
            and current_low < min(lows[index + 1:right_edge + 1])
        ):
            swing_lows.append({
                "index": index,
                "timestamp": candles[index]["timestamp"],
                "price": current_low,
                "confirmation_index": right_edge,
                "confirmation_timestamp": candles[right_edge]["timestamp"],
                "window": window,
            })

    return {
        "status": "ready",
        "window": window,
        "candles": len(candles),
        "swing_highs": swing_highs,
        "swing_lows": swing_lows,
        "confirmation_policy": "A pivot is reported only after all right-side confirmation candles are present.",
    }


def classify_structure(swings: dict) -> dict:
    if swings.get("status") != "ready":
        return {
            "status": "insufficient_data",
            "classification": "unknown",
            "direction": "unknown",
        }

    highs = swings.get("swing_highs") or []
    lows = swings.get("swing_lows") or []

    if len(highs) < 2 or len(lows) < 2:
        return {
            "status": "insufficient_swings",
            "classification": "unknown",
            "direction": "unknown",
            "swing_high_count": len(highs),
            "swing_low_count": len(lows),
        }

    higher_high = highs[-1]["price"] > highs[-2]["price"]
    higher_low = lows[-1]["price"] > lows[-2]["price"]
    lower_high = highs[-1]["price"] < highs[-2]["price"]
    lower_low = lows[-1]["price"] < lows[-2]["price"]

    if higher_high and higher_low:
        classification, direction = "higher_high_higher_low", "bullish"
    elif lower_high and lower_low:
        classification, direction = "lower_high_lower_low", "bearish"
    else:
        classification, direction = "mixed_structure", "unknown"

    return {
        "status": "ready",
        "classification": classification,
        "direction": direction,
        "swing_high_count": len(highs),
        "swing_low_count": len(lows),
        "last_swing_high": highs[-1],
        "previous_swing_high": highs[-2],
        "last_swing_low": lows[-1],
        "previous_swing_low": lows[-2],
        "method": "Two most recent confirmed swing highs and lows; equal or conflicting sequences remain unclassified.",
    }

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from app.intelligence.indicators import calculate_atr, calculate_indicators


def classify_market_regime(
    indicators: dict,
    atr_history: list[float],
    baseline_period: int = 20,
) -> dict:
    """Classify volatility and broad market state from supplied ATR history."""
    if not isinstance(baseline_period, int) or isinstance(baseline_period, bool) or baseline_period < 5:
        raise ValueError("Baseline period must be an integer of at least five.")

    if not isinstance(indicators, dict) or indicators.get("status") != "ready":
        return {
            "status": "insufficient_data",
            "regime": "unknown",
            "volatility": "unknown",
            "reason": "Indicator inputs are not ready.",
        }

    valid_atr = []
    for value in atr_history:
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if np.isfinite(number) and number > 0:
            valid_atr.append(number)

    if len(valid_atr) < baseline_period + 1:
        return {
            "status": "insufficient_data",
            "regime": "unknown",
            "volatility": "unknown",
            "required_atr_values": baseline_period + 1,
            "available_atr_values": len(valid_atr),
        }

    current_atr = float(valid_atr[-1])
    baseline_values = valid_atr[-(baseline_period + 1):-1]
    baseline_atr = float(np.median(baseline_values))

    try:
        ema_fast = float(indicators["ema_20"])
        ema_slow = float(indicators["ema_50"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Ready indicators must include EMA 20 and EMA 50.") from exc

    if not all(np.isfinite(value) for value in (current_atr, baseline_atr, ema_fast, ema_slow)):
        raise ValueError("Regime inputs must be finite numbers.")
    if current_atr <= 0 or baseline_atr <= 0:
        return {
            "status": "insufficient_data",
            "regime": "unknown",
            "volatility": "unknown",
            "reason": "ATR values must be positive.",
        }

    volatility_ratio = current_atr / baseline_atr
    trend_strength = abs(ema_fast - ema_slow) / current_atr

    volatility = (
        "high" if volatility_ratio >= 1.5
        else "low" if volatility_ratio <= 0.7
        else "normal"
    )
    regime = (
        "trending" if trend_strength >= 0.5
        else "ranging" if trend_strength <= 0.25
        else "transitional"
    )
    direction = (
        "bullish" if ema_fast > ema_slow
        else "bearish" if ema_fast < ema_slow
        else "neutral"
    )

    return {
        "status": "ready",
        "regime": regime,
        "direction": direction,
        "volatility": volatility,
        "current_atr": round(current_atr, 10),
        "baseline_atr": round(baseline_atr, 10),
        "volatility_ratio": round(volatility_ratio, 4),
        "trend_strength": round(trend_strength, 4),
        "baseline_period": baseline_period,
        "method": "ATR(14) versus median of preceding ATR observations; EMA20/EMA50 distance normalised by ATR.",
        "interpretation": "Descriptive regime classification, not a forecast or trade instruction.",
    }


def analyse_market_regime(
    candles: list[dict[str, Any]],
    baseline_period: int = 20,
) -> dict:
    """Calculate a causal regime snapshot from chronologically ordered OHLC candles."""
    if not isinstance(candles, list):
        raise ValueError("Candles must be supplied as a list.")

    minimum = max(50, 14 + baseline_period + 2)
    if len(candles) < minimum:
        return {
            "status": "insufficient_data",
            "regime": "unknown",
            "volatility": "unknown",
            "required_candles": minimum,
            "available_candles": len(candles),
        }

    data = pd.DataFrame(candles)
    required = ["timestamp", "open", "high", "low", "close"]
    missing = [column for column in required if column not in data.columns]
    if missing:
        raise ValueError(f"Missing candle fields: {', '.join(missing)}")

    timestamps = data["timestamp"].astype(str).tolist()
    if any(not value.strip() for value in timestamps):
        raise ValueError("Candle timestamps must not be empty.")
    if timestamps != sorted(timestamps) or len(set(timestamps)) != len(timestamps):
        raise ValueError("Candle timestamps must be strictly increasing.")

    for column in ("open", "high", "low", "close"):
        data[column] = pd.to_numeric(data[column], errors="raise")

    prices = data[["open", "high", "low", "close"]].to_numpy(dtype=float)
    if not np.isfinite(prices).all():
        raise ValueError("Non-finite market prices detected.")
    if (data["high"] < data[["open", "close", "low"]].max(axis=1)).any():
        raise ValueError("Inconsistent candle high values.")
    if (data["low"] > data[["open", "close", "high"]].min(axis=1)).any():
        raise ValueError("Inconsistent candle low values.")

    indicators = calculate_indicators(candles)
    if indicators.get("status") != "ready":
        return {
            "status": "insufficient_data",
            "regime": "unknown",
            "volatility": "unknown",
            "reason": "Indicator calculation did not complete.",
        }

    atr_series = calculate_atr(data, 14).dropna()
    return classify_market_regime(
        indicators,
        atr_series.astype(float).tolist(),
        baseline_period=baseline_period,
    )


from typing import Any

import pandas as pd

from app.intelligence.indicators import calculate_indicators


STRATEGY_NAME = "KITT EMA-RSI Research Strategy"
STRATEGY_VERSION = "1.0.0"

MINIMUM_CANDLES = 100


def evaluate_strategy(candles: list[dict[str, Any]]) -> dict:
    """
    Evaluate historical market conditions.

    This function produces research classifications only.
    It does not execute or submit orders.
    """

    if len(candles) < MINIMUM_CANDLES:
        return {
            "status": "insufficient_data",
            "strategy": STRATEGY_NAME,
            "version": STRATEGY_VERSION,
            "signal": "no_signal",
            "reason": (
                f"At least {MINIMUM_CANDLES} candles "
                "are required."
            ),
            "execution_enabled": False,
        }

    dataframe = pd.DataFrame(candles)

    required_columns = {
        "timestamp",
        "open",
        "high",
        "low",
        "close",
    }

    if not required_columns.issubset(dataframe.columns):
        return {
            "status": "invalid_data",
            "strategy": STRATEGY_NAME,
            "version": STRATEGY_VERSION,
            "signal": "no_signal",
            "reason": "Required candle columns are missing.",
            "execution_enabled": False,
        }

    dataframe = dataframe.sort_values(
        "timestamp"
    ).reset_index(drop=True)

    if dataframe["timestamp"].duplicated().any():
        return {
            "status": "invalid_data",
            "strategy": STRATEGY_NAME,
            "version": STRATEGY_VERSION,
            "signal": "no_signal",
            "reason": "Duplicate candle timestamps detected.",
            "execution_enabled": False,
        }

    try:
        indicators = calculate_indicators(dataframe)
    except (ValueError, TypeError, KeyError) as error:
        return {
            "status": "invalid_data",
            "strategy": STRATEGY_NAME,
            "version": STRATEGY_VERSION,
            "signal": "no_signal",
            "reason": f"Indicator calculation failed: {error}",
            "execution_enabled": False,
        }

    if not isinstance(indicators, dict):
        return {
            "status": "invalid_data",
            "strategy": STRATEGY_NAME,
            "version": STRATEGY_VERSION,
            "signal": "no_signal",
            "reason": "Unexpected indicator output format.",
            "execution_enabled": False,
        }

    if indicators.get("status") != "ready":
        return {
            "status": indicators.get(
                "status", "insufficient_data"
            ),
            "strategy": STRATEGY_NAME,
            "version": STRATEGY_VERSION,
            "signal": "no_signal",
            "reason": "Indicator calculation is not ready.",
            "execution_enabled": False,
        }

    required_indicators = {
        "close": "close",
        "ema20": "ema_20",
        "ema50": "ema_50",
        "rsi14": "rsi_14",
        "atr14": "atr_14",
        "atr_percent": "atr_percentage",
    }

    try:
        values = {
            output_key: float(indicators[input_key])
            for output_key, input_key
            in required_indicators.items()
        }

        previous_ema20 = float(
            indicators["previous_ema_20"]
        )

    except (KeyError, TypeError, ValueError):
        return {
            "status": "invalid_data",
            "strategy": STRATEGY_NAME,
            "version": STRATEGY_VERSION,
            "signal": "no_signal",
            "reason": "Required indicator values are missing.",
            "execution_enabled": False,
        }

    if not all(
        pd.notna(value)
        for value in [*values.values(), previous_ema20]
    ):
        return {
            "status": "invalid_data",
            "strategy": STRATEGY_NAME,
            "version": STRATEGY_VERSION,
            "signal": "no_signal",
            "reason": "One or more indicators are unavailable.",
            "execution_enabled": False,
        }

    close = values["close"]
    ema20 = values["ema20"]
    ema50 = values["ema50"]
    rsi = values["rsi14"]

    ema_rising = ema20 > previous_ema20
    ema_falling = ema20 < previous_ema20

    bullish_conditions = {
        "ema_alignment": ema20 > ema50,
        "ema_direction": ema_rising,
        "price_position": close > ema20,
        "rsi_range": 50 <= rsi <= 70,
    }

    bearish_conditions = {
        "ema_alignment": ema20 < ema50,
        "ema_direction": ema_falling,
        "price_position": close < ema20,
        "rsi_range": 30 <= rsi <= 50,
    }

    reasons = []

    if all(bullish_conditions.values()):
        signal = "bullish_watch"
        reasons.append(
            "Bullish EMA alignment and momentum conditions."
        )

    elif all(bearish_conditions.values()):
        signal = "bearish_watch"
        reasons.append(
            "Bearish EMA alignment and momentum conditions."
        )

    else:
        signal = "no_signal"
        reasons.append(
            "The complete strategy conditions are not satisfied."
        )

    return {
        "status": "ready",
        "strategy": STRATEGY_NAME,
        "version": STRATEGY_VERSION,
        "signal": signal,
        "timestamp": str(
            indicators.get("indicator_timestamp", "")
        ),
        "conditions": {
            "bullish": bullish_conditions,
            "bearish": bearish_conditions,
        },
        "metrics": values,
        "reasons": reasons,
        "execution_enabled": False,
    }

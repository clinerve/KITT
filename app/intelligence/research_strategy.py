
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from app.intelligence.indicators import (
    calculate_ema,
    calculate_rsi,
    calculate_atr,
)


RESEARCH_STRATEGY_VERSION = "1.0.0"


def evaluate_research_strategy(
    candles: list[dict[str, Any]],
    parameters: dict,
) -> dict:
    fast = int(parameters["ema_fast"])
    slow = int(parameters["ema_slow"])
    rsi_period = int(parameters["rsi_period"])
    atr_period = int(parameters["atr_period"])

    if len(candles) < max(100, slow + 2, rsi_period + 2, atr_period + 2):
        return {
            "status": "insufficient_data",
            "signal": "no_signal",
            "execution_enabled": False,
        }

    dataframe = pd.DataFrame(candles)

    required = {"timestamp", "open", "high", "low", "close"}

    if not required.issubset(dataframe.columns):
        return {
            "status": "invalid_data",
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
            "signal": "no_signal",
            "reason": "Duplicate candle timestamps detected.",
            "execution_enabled": False,
        }

    for column in ("open", "high", "low", "close"):
        dataframe[column] = pd.to_numeric(
            dataframe[column],
            errors="raise",
        )

    prices = dataframe[
        ["open", "high", "low", "close"]
    ].to_numpy(dtype=float)

    if not np.isfinite(prices).all():
        return {
            "status": "invalid_data",
            "signal": "no_signal",
            "reason": "Non-finite candle prices detected.",
            "execution_enabled": False,
        }

    dataframe["ema_fast"] = calculate_ema(
        dataframe["close"], fast
    )

    dataframe["ema_slow"] = calculate_ema(
        dataframe["close"], slow
    )

    dataframe["rsi"] = calculate_rsi(
        dataframe["close"], rsi_period
    )

    dataframe["atr"] = calculate_atr(
        dataframe, atr_period
    )

    latest = dataframe.iloc[-1]
    previous = dataframe.iloc[-2]

    values = {
        "close": float(latest["close"]),
        "ema_fast": float(latest["ema_fast"]),
        "ema_slow": float(latest["ema_slow"]),
        "previous_ema_fast": float(previous["ema_fast"]),
        "rsi": float(latest["rsi"]),
        "atr": float(latest["atr"]),
    }

    if not all(np.isfinite(value) for value in values.values()):
        return {
            "status": "insufficient_data",
            "signal": "no_signal",
            "reason": "Indicator values are not ready.",
            "execution_enabled": False,
        }

    config = parameters

    bullish = {
        "ema_alignment": values["ema_fast"] > values["ema_slow"],
        "ema_direction": (
            values["ema_fast"] > values["previous_ema_fast"]
        ),
        "price_position": values["close"] > values["ema_fast"],
        "rsi_range": (
            config["bullish_rsi_min"]
            <= values["rsi"]
            <= config["bullish_rsi_max"]
        ),
    }

    bearish = {
        "ema_alignment": values["ema_fast"] < values["ema_slow"],
        "ema_direction": (
            values["ema_fast"] < values["previous_ema_fast"]
        ),
        "price_position": values["close"] < values["ema_fast"],
        "rsi_range": (
            config["bearish_rsi_min"]
            <= values["rsi"]
            <= config["bearish_rsi_max"]
        ),
    }

    if all(bullish.values()):
        signal = "bullish_watch"
    elif all(bearish.values()):
        signal = "bearish_watch"
    else:
        signal = "no_signal"

    return {
        "status": "ready",
        "strategy": "KITT Parameterized Research Strategy",
        "version": RESEARCH_STRATEGY_VERSION,
        "signal": signal,
        "timestamp": str(latest["timestamp"]),
        "conditions": {
            "bullish": bullish,
            "bearish": bearish,
        },
        "metrics": values,
        "execution_enabled": False,
    }

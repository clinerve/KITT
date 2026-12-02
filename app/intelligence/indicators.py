import numpy as np
import pandas as pd


def calculate_ema(series, period):
    return series.ewm(
        span=period,
        adjust=False,
        min_periods=period
    ).mean()


def calculate_rsi(series, period=14):
    delta = series.diff()

    gains = delta.clip(lower=0)
    losses = -delta.clip(upper=0)

    average_gain = gains.ewm(
        alpha=1 / period,
        adjust=False,
        min_periods=period
    ).mean()

    average_loss = losses.ewm(
        alpha=1 / period,
        adjust=False,
        min_periods=period
    ).mean()

    relative_strength = (
        average_gain / average_loss.replace(0, np.nan)
    )

    rsi = 100 - (100 / (1 + relative_strength))

    rsi = rsi.mask(
        (average_loss == 0) & (average_gain > 0),
        100
    )

    rsi = rsi.mask(
        (average_gain == 0) & (average_loss > 0),
        0
    )

    rsi = rsi.mask(
        (average_gain == 0) & (average_loss == 0),
        50
    )

    return rsi


def calculate_atr(data, period=14):
    previous_close = data["close"].shift(1)

    true_range = pd.concat(
        [
            data["high"] - data["low"],
            (data["high"] - previous_close).abs(),
            (data["low"] - previous_close).abs()
        ],
        axis=1
    ).max(axis=1)

    return true_range.ewm(
        alpha=1 / period,
        adjust=False,
        min_periods=period
    ).mean()


def calculate_indicators(candles):
    if len(candles) < 50:
        return {
            "status": "insufficient_data",
            "required_candles": 50,
            "available_candles": len(candles)
        }

    data = pd.DataFrame(candles)

    numeric_columns = [
        "open",
        "high",
        "low",
        "close"
    ]

    for column in numeric_columns:
        data[column] = pd.to_numeric(
            data[column],
            errors="raise"
        )

    data = data.sort_values(
        "timestamp"
    ).reset_index(drop=True)

    if not np.isfinite(
        data[numeric_columns].to_numpy(dtype=float)
    ).all():
        raise ValueError("Non-finite market prices detected")

    data["ema_20"] = calculate_ema(
        data["close"], 20
    )

    data["ema_50"] = calculate_ema(
        data["close"], 50
    )

    data["rsi_14"] = calculate_rsi(
        data["close"], 14
    )

    data["atr_14"] = calculate_atr(
        data, 14
    )

    latest = data.iloc[-1]

    previous = data.iloc[-2]

    close = float(latest["close"])
    atr = float(latest["atr_14"])

    return {
        "status": "ready",
        "ema_20": float(latest["ema_20"]),
        "ema_50": float(latest["ema_50"]),
        "previous_ema_20": float(previous["ema_20"]),
        "rsi_14": float(latest["rsi_14"]),
        "atr_14": atr,
        "atr_percentage": (
            atr / close * 100 if close else None
        ),
        "close": close,
        "indicator_timestamp": latest["timestamp"]
    }

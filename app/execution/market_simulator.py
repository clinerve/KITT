from math import isfinite
from typing import Any


DEFAULT_SPREADS = {
    "EURUSD": 0.00012,
    "XAUUSD": 0.30,
}

DEFAULT_SLIPPAGE = {
    "EURUSD": 0.00002,
    "XAUUSD": 0.05,
}


def validate_candle(candle: dict) -> dict:
    required = (
        "timestamp",
        "open",
        "high",
        "low",
        "close",
    )

    if not isinstance(candle, dict):
        raise ValueError("Candle must be a dictionary.")

    for field in required:
        if field not in candle:
            raise ValueError(
                f"Missing candle field: {field}"
            )

    prices = {}

    for field in ("open", "high", "low", "close"):
        value = candle[field]

        if isinstance(value, bool):
            raise ValueError(
                f"Invalid candle price: {field}"
            )

        try:
            value = float(value)
        except (TypeError, ValueError):
            raise ValueError(
                f"Invalid candle price: {field}"
            )

        if not isfinite(value) or value <= 0:
            raise ValueError(
                f"Invalid candle price: {field}"
            )

        prices[field] = value

    if prices["high"] < max(
        prices["open"],
        prices["low"],
        prices["close"],
    ):
        raise ValueError("Invalid candle high.")

    if prices["low"] > min(
        prices["open"],
        prices["high"],
        prices["close"],
    ):
        raise ValueError("Invalid candle low.")

    timestamp = candle["timestamp"]

    if not isinstance(timestamp, str) or not timestamp:
        raise ValueError("Invalid candle timestamp.")

    return {
        "timestamp": timestamp,
        **prices,
    }


def validate_candle_sequence(candles: list) -> list:
    if not isinstance(candles, list) or not candles:
        raise ValueError("Historical candles are required.")

    normalized = []
    previous_timestamp = None

    for candle in candles:
        current = validate_candle(candle)

        if (
            previous_timestamp is not None
            and current["timestamp"] <= previous_timestamp
        ):
            raise ValueError(
                "Historical candles must be chronological."
            )

        previous_timestamp = current["timestamp"]
        normalized.append(current)

    return normalized


def get_simulation_costs(
    symbol: str,
    spread: float | None = None,
    slippage: float | None = None,
) -> dict:

    if symbol not in DEFAULT_SPREADS:
        raise ValueError("Unsupported simulation symbol.")

    spread = (
        DEFAULT_SPREADS[symbol]
        if spread is None
        else spread
    )

    slippage = (
        DEFAULT_SLIPPAGE[symbol]
        if slippage is None
        else slippage
    )

    for name, value in (
        ("spread", spread),
        ("slippage", slippage),
    ):
        if isinstance(value, bool):
            raise ValueError(f"Invalid {name}.")

        if not isinstance(value, (int, float)):
            raise ValueError(f"Invalid {name}.")

        if not isfinite(value) or value < 0:
            raise ValueError(f"Invalid {name}.")

    return {
        "spread": float(spread),
        "slippage": float(slippage),
    }


def simulate_market_price(
    candle: dict,
    symbol: str,
    side: str,
    spread: float | None = None,
    slippage: float | None = None,
) -> dict:

    candle = validate_candle(candle)

    if side not in {"long", "short"}:
        raise ValueError("Unsupported execution side.")

    costs = get_simulation_costs(
        symbol=symbol,
        spread=spread,
        slippage=slippage,
    )

    midpoint = candle["open"]
    half_spread = costs["spread"] / 2

    if side == "long":
        fill_price = (
            midpoint
            + half_spread
            + costs["slippage"]
        )
    else:
        fill_price = (
            midpoint
            - half_spread
            - costs["slippage"]
        )

    if fill_price <= 0:
        raise ValueError("Invalid simulated fill price.")

    return {
        "symbol": symbol,
        "side": side,
        "candle_timestamp": candle["timestamp"],
        "reference_price": midpoint,
        "fill_price": fill_price,
        "spread": costs["spread"],
        "slippage": costs["slippage"],
        "simulation_mode": "historical_paper",
    }


from __future__ import annotations

from datetime import datetime, timezone
from math import isfinite
from typing import Any
from uuid import uuid4

from app.intelligence.research_strategy import (
    evaluate_research_strategy,
)
from app.intelligence.data_access import validate_dataset_integrity


BACKTEST_ENGINE_VERSION = "1.0.0"

SUPPORTED_SYMBOLS = {"EURUSD", "XAUUSD"}

DEFAULT_COSTS = {
    "EURUSD": {"spread": 0.00012, "slippage": 0.00002},
    "XAUUSD": {"spread": 0.30, "slippage": 0.05},
}

DEFAULT_PARAMETERS = {
    "ema_fast": 20,
    "ema_slow": 50,
    "rsi_period": 14,
    "atr_period": 14,
    "bullish_rsi_min": 50.0,
    "bullish_rsi_max": 70.0,
    "bearish_rsi_min": 30.0,
    "bearish_rsi_max": 50.0,
    "stop_atr": 1.5,
    "target_atr": 2.0,
    "minimum_candles": 100,
}

def _number(value: Any, field: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be numeric.")

    try:
        result = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be numeric.")

    if not isfinite(result):
        raise ValueError(f"{field} must be finite.")

    return result


def validate_backtest_parameters(
    parameters: dict | None = None,
) -> dict:
    if parameters is None:
        parameters = {}

    if not isinstance(parameters, dict):
        raise ValueError("parameters must be an object.")

    unknown = set(parameters) - set(DEFAULT_PARAMETERS)

    if unknown:
        raise ValueError(
            f"Unsupported parameters: {sorted(unknown)}"
        )

    result = {**DEFAULT_PARAMETERS, **parameters}

    integer_fields = (
        "ema_fast",
        "ema_slow",
        "rsi_period",
        "atr_period",
        "minimum_candles",
    )

    for field in integer_fields:
        value = result[field]

        if isinstance(value, bool):
            raise ValueError(f"{field} must be an integer.")

        if not isinstance(value, int):
            raise ValueError(f"{field} must be an integer.")

    if result["ema_fast"] < 2:
        raise ValueError("ema_fast must be at least 2.")

    if result["ema_slow"] <= result["ema_fast"]:
        raise ValueError(
            "ema_slow must be greater than ema_fast."
        )

    for field in ("rsi_period", "atr_period"):
        if result[field] < 2:
            raise ValueError(f"{field} must be at least 2.")

    for field in (
        "bullish_rsi_min",
        "bullish_rsi_max",
        "bearish_rsi_min",
        "bearish_rsi_max",
        "stop_atr",
        "target_atr",
    ):
        result[field] = _number(result[field], field)

    if not (
        0 <= result["bullish_rsi_min"]
        < result["bullish_rsi_max"] <= 100
    ):
        raise ValueError("Invalid bullish RSI range.")

    if not (
        0 <= result["bearish_rsi_min"]
        < result["bearish_rsi_max"] <= 100
    ):
        raise ValueError("Invalid bearish RSI range.")

    if result["stop_atr"] <= 0:
        raise ValueError("stop_atr must be positive.")

    if result["target_atr"] <= 0:
        raise ValueError("target_atr must be positive.")

    minimum_required = max(
        100,
        result["ema_slow"] + 2,
        result["rsi_period"] + 2,
        result["atr_period"] + 2,
    )

    if result["minimum_candles"] < minimum_required:
        raise ValueError(
            f"minimum_candles must be at least "
            f"{minimum_required} for these indicator settings."
        )

    return result

def _validate_candle(candle: dict) -> None:
    required = ("timestamp", "open", "high", "low", "close")

    for field in required:
        if field not in candle:
            raise ValueError(
                f"Candle is missing required field: {field}"
            )

    open_price = _number(candle["open"], "open")
    high = _number(candle["high"], "high")
    low = _number(candle["low"], "low")
    close = _number(candle["close"], "close")

    if min(open_price, high, low, close) <= 0:
        raise ValueError("Candle prices must be positive.")

    if high < max(open_price, low, close):
        raise ValueError("Candle high is invalid.")

    if low > min(open_price, high, close):
        raise ValueError("Candle low is invalid.")


def _exit_on_candle(
    side: str,
    candle: dict,
    stop_price: float,
    target_price: float,
) -> tuple[str, float] | None:
    high = float(candle["high"])
    low = float(candle["low"])

    if side == "long":
        stop_hit = low <= stop_price
        target_hit = high >= target_price
    else:
        stop_hit = high >= stop_price
        target_hit = low <= target_price

    # Conservative rule: if both levels are reached in one candle,
    # assume the stop was reached first.
    if stop_hit:
        return "stop_loss", stop_price

    if target_hit:
        return "take_profit", target_price

    return None


def _calculate_trade(
    side: str,
    entry_mid: float,
    exit_mid: float,
    spread: float,
    slippage: float,
) -> dict:
    half_spread = spread / 2

    if side == "long":
        entry_fill = entry_mid + half_spread + slippage
        exit_fill = exit_mid - half_spread - slippage
        gross_pnl = exit_mid - entry_mid
    else:
        entry_fill = entry_mid - half_spread - slippage
        exit_fill = exit_mid + half_spread + slippage
        gross_pnl = entry_mid - exit_mid

    total_cost = (
        abs(entry_fill - entry_mid)
        + abs(exit_fill - exit_mid)
    )

    return {
        "entry_price": entry_fill,
        "exit_price": exit_fill,
        "gross_pnl": gross_pnl,
        "costs": total_cost,
        "net_pnl": gross_pnl - total_cost,
    }


def run_historical_backtest(
    candles: list[dict],
    symbol: str,
    timeframe: str,
    source: str,
    parameters: dict | None = None,
    spread: float | None = None,
    slippage: float | None = None,
    evaluation_start_index: int = 0,
) -> dict:
    symbol = str(symbol).upper().strip()

    if symbol not in SUPPORTED_SYMBOLS:
        raise ValueError("Unsupported backtest symbol.")

    if not isinstance(candles, list):
        raise ValueError("candles must be a list.")

    config = validate_backtest_parameters(parameters)

    if len(candles) < config["minimum_candles"] + 1:
        raise ValueError(
            "Not enough candles for this backtest. "
            "At least minimum_candles + 1 are required."
        )

    for candle in candles:
        _validate_candle(candle)

    integrity = validate_dataset_integrity(candles)

    if not integrity["valid"]:
        raise ValueError({
            "message": "Historical dataset failed integrity checks.",
            "errors": integrity["errors"][:30],
        })

    costs = DEFAULT_COSTS[symbol]

    spread = _number(
        costs["spread"] if spread is None else spread,
        "spread",
    )
    slippage = _number(
        costs["slippage"] if slippage is None else slippage,
        "slippage",
    )

    if spread < 0 or slippage < 0:
        raise ValueError("Spread and slippage cannot be negative.")

    if isinstance(evaluation_start_index, bool) or not isinstance(evaluation_start_index, int):
        raise ValueError("evaluation_start_index must be an integer.")
    if not 0 <= evaluation_start_index < len(candles):
        raise ValueError("evaluation_start_index is outside the dataset.")

    trades = []
    index = config["minimum_candles"] - 1

    while index < len(candles) - 1:
        if index < evaluation_start_index:
            index += 1
            continue
        history = candles[:index + 1]

        analysis = evaluate_research_strategy(
    history,
    config,
)

        signal = analysis.get("signal")
        if analysis.get("status") != "ready":
            index += 1
            continue

        if signal not in ("bullish_watch", "bearish_watch"):
            index += 1
            continue

        metrics = analysis.get("metrics") or {}

        atr = _number(metrics.get("atr"), "atr")
        if atr <= 0:
            index += 1
            continue

        side = "long" if signal == "bullish_watch" else "short"

        # Signal is known only after this candle closes.
        # Entry is simulated at the next candle's open.
        entry_candle = candles[index + 1]
        entry_mid = float(entry_candle["open"])

        stop_distance = atr * config["stop_atr"]
        target_distance = atr * config["target_atr"]

        if side == "long":
            stop_price = entry_mid - stop_distance
            target_price = entry_mid + target_distance
        else:
            stop_price = entry_mid + stop_distance
            target_price = entry_mid - target_distance

        exit_reason = "end_of_dataset"
        exit_mid = float(candles[-1]["close"])
        exit_index = len(candles) - 1

        for future_index in range(index + 1, len(candles)):
            outcome = _exit_on_candle(
                side,
                candles[future_index],
                stop_price,
                target_price,
            )

            if outcome is not None:
                exit_reason, exit_mid = outcome
                exit_index = future_index
                break

        trade_result = _calculate_trade(
            side=side,
            entry_mid=entry_mid,
            exit_mid=exit_mid,
            spread=spread,
            slippage=slippage,
        )

        trades.append({
            "trade_id": str(uuid4()),
            "symbol": symbol,
            "timeframe": timeframe,
            "source": source,
            "side": side,
            "signal": signal,
            "signal_timestamp": str(
                candles[index]["timestamp"]
            ),
            "entry_timestamp": str(
                entry_candle["timestamp"]
            ),
            "exit_timestamp": str(
                candles[exit_index]["timestamp"]
            ),
            "entry_price": trade_result["entry_price"],
            "exit_price": trade_result["exit_price"],
            "stop_price": stop_price,
            "target_price": target_price,
            "atr_at_entry": atr,
            "gross_pnl": trade_result["gross_pnl"],
            "costs": trade_result["costs"],
            "net_pnl": trade_result["net_pnl"],
            "exit_reason": exit_reason,
        })

        # One position at a time. Resume after the exit candle.
        index = max(index + 1, exit_index + 1)

    net_values = [trade["net_pnl"] for trade in trades]
    gross_values = [trade["gross_pnl"] for trade in trades]

    wins = sum(value > 0 for value in net_values)
    losses = sum(value < 0 for value in net_values)
    total_net = sum(net_values)
    total_gross = sum(gross_values)
    total_costs = sum(trade["costs"] for trade in trades)

    winning_total = sum(value for value in net_values if value > 0)
    losing_total = abs(sum(value for value in net_values if value < 0))

    profit_factor = (
        winning_total / losing_total
        if losing_total > 0
        else None
    )

    equity = 0.0
    peak = 0.0
    max_drawdown = 0.0

    for value in net_values:
        equity += value
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, peak - equity)

    count = len(trades)

    return {
        "backtest_id": str(uuid4()),
        "engine_version": BACKTEST_ENGINE_VERSION,
        "status": "completed",
        "symbol": symbol,
        "timeframe": timeframe,
        "source": source,
        "parameters": config,
        "cost_assumptions": {
            "spread": spread,
            "slippage": slippage,
            "quantity": 1.0,
        },
        "dataset": {
            "candles": len(candles),
            "period_start": str(candles[0]["timestamp"]),
            "period_end": str(candles[-1]["timestamp"]),
            "evaluation_start_index": evaluation_start_index,
            "evaluation_start_timestamp": str(candles[evaluation_start_index]["timestamp"]),
        },
        "metrics": {
            "trade_count": count,
            "wins": wins,
            "losses": losses,
            "breakeven": count - wins - losses,
            "win_rate": (
                wins / count * 100 if count else 0.0
            ),
            "gross_pnl": total_gross,
            "total_costs": total_costs,
            "net_pnl": total_net,
            "average_net_pnl": (
                total_net / count if count else 0.0
            ),
            "profit_factor": profit_factor,
            "max_drawdown": max_drawdown,
        },
        "trades": trades,
        "execution_enabled": False,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

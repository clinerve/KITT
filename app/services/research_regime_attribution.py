from __future__ import annotations

from collections import defaultdict
from math import isfinite
from typing import Any

from app.intelligence.regime import analyse_market_regime

REGIME_ATTRIBUTION_VERSION = "1.0.0"
DEFAULT_LOOKBACK = 250
MINIMUM_GROUP_SAMPLE = 5


def _metrics(trades: list[dict]) -> dict:
    values = []
    for trade in trades:
        try:
            value = float(trade["net_pnl"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Every attributed trade requires numeric net_pnl.") from exc
        if not isfinite(value):
            raise ValueError("Attributed trade net_pnl must be finite.")
        values.append(value)
    count = len(values)
    wins = sum(value > 0 for value in values)
    gross_profit = sum(value for value in values if value > 0)
    gross_loss = abs(sum(value for value in values if value < 0))
    equity = peak = drawdown = 0.0
    for value in values:
        equity += value
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    return {
        "trade_count": count,
        "wins": wins,
        "losses": sum(value < 0 for value in values),
        "win_rate": round(wins / count * 100, 2) if count else None,
        "net_pnl": round(sum(values), 8),
        "average_net_pnl": round(sum(values) / count, 8) if count else None,
        "profit_factor": round(gross_profit / gross_loss, 6) if gross_loss else None,
        "maximum_drawdown": round(drawdown, 8),
        "sample_status": "descriptive_only" if count >= MINIMUM_GROUP_SAMPLE else "small_sample",
        "minimum_descriptive_sample": MINIMUM_GROUP_SAMPLE,
    }


def attribute_trade_regimes(
    candles: list[dict[str, Any]],
    trades: list[dict[str, Any]],
    lookback: int = DEFAULT_LOOKBACK,
) -> dict:
    """Attach causal regime labels using only candles through each signal close."""
    if not isinstance(candles, list) or not isinstance(trades, list):
        raise ValueError("candles and trades must be lists.")
    if isinstance(lookback, bool) or not isinstance(lookback, int) or not 50 <= lookback <= 1000:
        raise ValueError("lookback must be an integer between 50 and 1000.")
    timestamp_indexes = {}
    for index, candle in enumerate(candles):
        if not isinstance(candle, dict) or not candle.get("timestamp"):
            raise ValueError("Every candle requires a timestamp.")
        timestamp = str(candle["timestamp"])
        if timestamp in timestamp_indexes:
            raise ValueError("Candle timestamps must be unique for regime attribution.")
        timestamp_indexes[timestamp] = index

    cache = {}
    by_regime = defaultdict(list)
    by_volatility = defaultdict(list)
    by_combination = defaultdict(list)
    unclassified = 0
    for trade in trades:
        if not isinstance(trade, dict):
            raise ValueError("Every trade must be an object.")
        try:
            net_pnl = float(trade["net_pnl"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Every attributed trade requires numeric net_pnl.") from exc
        if not isfinite(net_pnl):
            raise ValueError("Attributed trade net_pnl must be finite.")
        timestamp = str(trade.get("signal_timestamp", ""))
        if timestamp not in timestamp_indexes:
            raise ValueError("Trade signal timestamp is not present in the source candles.")
        index = timestamp_indexes[timestamp]
        if index not in cache:
            start = max(0, index - lookback + 1)
            history = candles[start:index + 1]
            cache[index] = (
                analyse_market_regime(history)
                if len(history) >= 50
                else {"status": "insufficient_data", "regime": "unknown", "volatility": "unknown"}
            )
        classification = cache[index]
        ready = classification.get("status") == "ready"
        regime = classification.get("regime", "unknown") if ready else "unknown"
        volatility = classification.get("volatility", "unknown") if ready else "unknown"
        trade["regime_at_signal"] = regime
        trade["volatility_at_signal"] = volatility
        trade["regime_evidence_status"] = classification.get("status", "unknown")
        if not ready:
            unclassified += 1
            continue
        by_regime[regime].append(trade)
        by_volatility[volatility].append(trade)
        by_combination[f"{regime}/{volatility}"].append(trade)

    def summarize(groups):
        return {
            key: _metrics(sorted(items, key=lambda item: str(item.get("signal_timestamp", ""))))
            for key, items in sorted(groups.items())
        }

    classified = len(trades) - unclassified
    return {
        "version": REGIME_ATTRIBUTION_VERSION,
        "status": "ready" if classified else "insufficient_data",
        "lookback_candles": lookback,
        "classification_timing": "signal_candle_close",
        "classified_trades": classified,
        "unclassified_trades": unclassified,
        "by_regime": summarize(by_regime),
        "by_volatility": summarize(by_volatility),
        "by_regime_and_volatility": summarize(by_combination),
        "controls": {
            "uses_only_candles_at_or_before_signal": True,
            "future_candles_used_for_classification": False,
            "labels_are_descriptive_not_predictive": True,
            "execution_enabled": False,
        },
        "disclaimer": "Regime groups describe historical samples. Small groups are unstable and must not be treated as predictive evidence.",
    }

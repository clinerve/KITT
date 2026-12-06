from __future__ import annotations

from collections import Counter
from math import isfinite
from typing import Any

from app.intelligence.structure import detect_swing_points

LIQUIDITY_SWEEP_VERSION = "1.0.0"


def analyse_liquidity_sweeps(
    candles: list[dict[str, Any]],
    start_index: int,
    end_index_exclusive: int,
    swing_window: int = 3,
) -> dict:
    """Detect wick-through/close-back events at previously confirmed swing levels.

    This is an OHLC price-action proxy only. It does not observe resting orders,
    stop placement, order-book depth, or actual liquidity.
    """
    if not isinstance(candles, list):
        raise ValueError("candles must be a list.")
    if isinstance(start_index, bool) or not isinstance(start_index, int):
        raise ValueError("start_index must be an integer.")
    if isinstance(end_index_exclusive, bool) or not isinstance(end_index_exclusive, int):
        raise ValueError("end_index_exclusive must be an integer.")
    if not 0 <= start_index < end_index_exclusive <= len(candles):
        raise ValueError("Partition indexes must define a non-empty range.")
    if isinstance(swing_window, bool) or not isinstance(swing_window, int) or not 1 <= swing_window <= 20:
        raise ValueError("swing_window must be an integer between 1 and 20.")

    events: list[dict[str, Any]] = []
    counts: Counter[str] = Counter()
    consumed_levels: set[tuple[str, int]] = set()
    unclassified = 0

    for index in range(start_index, end_index_exclusive):
        if index == start_index:
            continue
        # Prefix ends before the current candle: only pivots confirmed earlier
        # than this candle can be considered candidate reference levels.
        swings = detect_swing_points(candles[:index], window=swing_window)
        if swings.get("status") != "ready":
            unclassified += 1
            continue

        candle = candles[index]
        try:
            high = float(candle["high"])
            low = float(candle["low"])
            close = float(candle["close"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Candle {index} has invalid OHLC values.") from exc
        if not all(isfinite(value) for value in (high, low, close)) or high < low:
            raise ValueError(f"Candle {index} has invalid finite OHLC bounds.")

        candidates = []
        confirmed_highs = [
            point for point in swings.get("swing_highs", [])
            if point.get("confirmation_index", index) < index
            and ("high", point.get("index")) not in consumed_levels
        ]
        confirmed_lows = [
            point for point in swings.get("swing_lows", [])
            if point.get("confirmation_index", index) < index
            and ("low", point.get("index")) not in consumed_levels
        ]
        if confirmed_highs:
            level = confirmed_highs[-1]
            price = float(level["price"])
            if high > price and close <= price:
                candidates.append(("buy_side_sweep", "buy_side", level, price))
        if confirmed_lows:
            level = confirmed_lows[-1]
            price = float(level["price"])
            if low < price and close >= price:
                candidates.append(("sell_side_sweep", "sell_side", level, price))

        for event_type, side, level, price in candidates:
            consumed_levels.add(( "high" if side == "buy_side" else "low", level["index"]))
            counts[event_type] += 1
            events.append({
                "index": index,
                "timestamp": candle.get("timestamp"),
                "event": event_type,
                "swept_side": side,
                "reference_level": price,
                "pivot_index": level["index"],
                "pivot_timestamp": level.get("timestamp"),
                "confirmation_index": level.get("confirmation_index"),
                "confirmation_timestamp": level.get("confirmation_timestamp"),
                "wick_extreme": high if side == "buy_side" else low,
                "close": close,
                "rejection_distance": round(
                    (high - price) if side == "buy_side" else (price - low), 10
                ),
                "definition": "wick_crossed_confirmed_swing_level_and_close_returned_to_or_inside_level",
            })

    return {
        "version": LIQUIDITY_SWEEP_VERSION,
        "status": "ready" if events else "no_sweep_events",
        "partition_start_index": start_index,
        "partition_end_index_exclusive": end_index_exclusive,
        "scored_candles": end_index_exclusive - start_index,
        "event_count": len(events),
        "event_counts": {key: counts[key] for key in ("buy_side_sweep", "sell_side_sweep")},
        "unclassified_candles": unclassified,
        "events": events,
        "swing_confirmation_window": swing_window,
        "consumed_reference_levels": len(consumed_levels),
        "controls": {
            "reference_levels_confirmed_before_event_candle": True,
            "wick_must_cross_reference_level": True,
            "close_must_return_to_or_inside_level": True,
            "each_reference_level_counted_once": True,
            "context_candles_not_scored": True,
            "events_partition_isolated": True,
            "uses_only_current_and_prior_ohlc": True,
            "order_book_or_resting_orders_observed": False,
            "execution_enabled": False,
        },
        "limitations": "A price-only proxy cannot establish that stop orders or resting liquidity were present or triggered. Results depend on candle timeframe and swing-window definition.",
        "disclaimer": "These are retrospective OHLC pattern labels, not forecasts, evidence of actual stop runs, or trade instructions.",
    }

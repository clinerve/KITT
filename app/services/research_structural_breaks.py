from __future__ import annotations

from collections import Counter
from typing import Any

from app.intelligence.structure import classify_structure, detect_swing_points

STRUCTURAL_BREAK_VERSION = "1.0.0"


def analyse_structural_breaks(
    candles: list[dict[str, Any]],
    start_index: int,
    end_index_exclusive: int,
    swing_window: int = 3,
) -> dict:
    """Identify close-confirmed breaks of previously confirmed swing levels.

    A level must have been confirmed before the break candle. Events are scored
    only inside the supplied partition; earlier candles are context only.
    """
    if not isinstance(candles, list):
        raise ValueError("candles must be a list.")
    if isinstance(start_index, bool) or not isinstance(start_index, int):
        raise ValueError("start_index must be an integer.")
    if isinstance(end_index_exclusive, bool) or not isinstance(end_index_exclusive, int):
        raise ValueError("end_index_exclusive must be an integer.")
    if not 0 <= start_index < end_index_exclusive <= len(candles):
        raise ValueError("Partition must start after one context candle and end within candles.")
    if isinstance(swing_window, bool) or not isinstance(swing_window, int) or not 1 <= swing_window <= 20:
        raise ValueError("swing_window must be an integer between 1 and 20.")

    events: list[dict[str, Any]] = []
    counts: Counter[str] = Counter()
    unclassified = 0
    for index in range(start_index, end_index_exclusive):
        if index == start_index:
            continue
        prior_history = candles[:index]
        current_history = candles[: index + 1]
        prior_swings = detect_swing_points(prior_history, window=swing_window)
        current_swings = detect_swing_points(current_history, window=swing_window)
        prior_structure = classify_structure(prior_swings)
        bias = prior_structure.get("direction") if prior_structure.get("status") == "ready" else "unknown"
        if current_swings.get("status") != "ready":
            unclassified += 1
            continue

        close = float(candles[index]["close"])
        previous_close = float(candles[index - 1]["close"])
        confirmed_highs = [
            point for point in current_swings.get("swing_highs", [])
            if point.get("confirmation_index", len(candles)) < index
        ]
        confirmed_lows = [
            point for point in current_swings.get("swing_lows", [])
            if point.get("confirmation_index", len(candles)) < index
        ]
        candidates = []
        if confirmed_highs:
            level = confirmed_highs[-1]
            price = float(level["price"])
            if previous_close <= price < close:
                event_type = "bullish_shift" if bias == "bearish" else (
                    "bullish_continuation" if bias == "bullish" else "bullish_break"
                )
                candidates.append((event_type, "bullish", level))
        if confirmed_lows:
            level = confirmed_lows[-1]
            price = float(level["price"])
            if previous_close >= price > close:
                event_type = "bearish_shift" if bias == "bullish" else (
                    "bearish_continuation" if bias == "bearish" else "bearish_break"
                )
                candidates.append((event_type, "bearish", level))

        for event_type, direction, level in candidates:
            counts[event_type] += 1
            events.append({
                "index": index,
                "timestamp": candles[index]["timestamp"],
                "event": event_type,
                "direction": direction,
                "prior_structure_bias": bias,
                "broken_level": float(level["price"]),
                "level_pivot_timestamp": level.get("timestamp"),
                "level_confirmation_timestamp": level.get("confirmation_timestamp"),
                "close": close,
                "confirmation": "candle_close_crossed_previously_confirmed_swing_level",
            })

    return {
        "version": STRUCTURAL_BREAK_VERSION,
        "status": "ready" if events else "no_confirmed_breaks",
        "partition_start_index": start_index,
        "partition_end_index_exclusive": end_index_exclusive,
        "scored_candles": end_index_exclusive - start_index,
        "event_count": len(events),
        "unclassified_candles": unclassified,
        "event_counts": {key: counts[key] for key in sorted(counts)},
        "events": events,
        "swing_confirmation_window": swing_window,
        "controls": {
            "level_confirmed_before_break_candle": True,
            "break_requires_candle_close_cross": True,
            "uses_only_current_and_prior_candles": True,
            "context_candles_are_not_scored": True,
            "events_cross_partition_boundaries": False,
            "first_partition_candle_used_only_as_boundary_context": True,
            "events_are_descriptive_not_predictive": True,
            "execution_enabled": False,
        },
        "disclaimer": "Structural breaks are historical close-confirmed observations, not forecasts or trade instructions. False breaks and later reversals remain possible.",
    }

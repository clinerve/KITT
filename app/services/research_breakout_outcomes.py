from __future__ import annotations

from collections import Counter
from math import isfinite
from typing import Any

FAILURE_ANALYSIS_VERSION = "1.0.0"


def analyse_breakout_outcomes(
    candles: list[dict[str, Any]],
    structural_breaks: dict[str, Any],
    start_index: int,
    end_index_exclusive: int,
    horizon_bars: int = 5,
) -> dict:
    """Label historical break outcomes using only subsequent in-partition closes.

    Labels are retrospective research annotations. Incomplete horizons remain
    pending; no future data beyond the partition is inspected.
    """
    if not isinstance(candles, list):
        raise ValueError("candles must be a list.")
    if isinstance(start_index, bool) or not isinstance(start_index, int):
        raise ValueError("start_index must be an integer.")
    if isinstance(end_index_exclusive, bool) or not isinstance(end_index_exclusive, int):
        raise ValueError("end_index_exclusive must be an integer.")
    if not 0 <= start_index < end_index_exclusive <= len(candles):
        raise ValueError("Partition indexes must define a non-empty range.")
    if isinstance(horizon_bars, bool) or not isinstance(horizon_bars, int) or not 1 <= horizon_bars <= 100:
        raise ValueError("horizon_bars must be an integer between 1 and 100.")
    if not isinstance(structural_breaks, dict) or not isinstance(structural_breaks.get("events"), list):
        raise ValueError("structural_breaks must contain an events list.")

    outcomes: list[dict[str, Any]] = []
    counts: Counter[str] = Counter()
    for event in structural_breaks["events"]:
        if not isinstance(event, dict):
            raise ValueError("Each structural break event must be an object.")
        index = event.get("index")
        if isinstance(index, bool) or not isinstance(index, int) or not start_index <= index < end_index_exclusive:
            raise ValueError("Every break event must belong to the scored partition.")
        direction = event.get("direction")
        if direction not in ("bullish", "bearish"):
            raise ValueError("Break event direction must be bullish or bearish.")
        try:
            level = float(event["broken_level"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Break event must contain a numeric broken_level.") from exc
        if not isfinite(level):
            raise ValueError("Break level must be finite.")

        available = min(horizon_bars, end_index_exclusive - index - 1)
        observed = candles[index + 1:index + 1 + available]
        closes = []
        for offset, candle in enumerate(observed, start=1):
            if not isinstance(candle, dict):
                raise ValueError("Outcome candles must be objects.")
            try:
                close = float(candle["close"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("Outcome candle close must be numeric.") from exc
            if not isfinite(close):
                raise ValueError("Outcome candle close must be finite.")
            closes.append({"bars_after_break": offset, "timestamp": candle.get("timestamp"), "close": close})

        failed_at = next((
            item for item in closes
            if (direction == "bullish" and item["close"] <= level)
            or (direction == "bearish" and item["close"] >= level)
        ), None)
        complete = available == horizon_bars
        if failed_at is not None:
            outcome = "failed_reentry"
        elif complete:
            outcome = "held_through_horizon"
        else:
            outcome = "pending_insufficient_horizon"
        counts[outcome] += 1
        outcomes.append({
            "event_index": index,
            "event_timestamp": event.get("timestamp"),
            "event": event.get("event"),
            "direction": direction,
            "broken_level": level,
            "horizon_bars": horizon_bars,
            "bars_observed": available,
            "horizon_complete": complete,
            "outcome": outcome,
            "failure_timestamp": failed_at["timestamp"] if failed_at else None,
            "failure_bars_after_break": failed_at["bars_after_break"] if failed_at else None,
            "final_observed_close": closes[-1]["close"] if closes else None,
        })

    total = len(outcomes)
    completed = counts["failed_reentry"] + counts["held_through_horizon"]
    return {
        "version": FAILURE_ANALYSIS_VERSION,
        "status": "ready" if total else "no_break_events",
        "horizon_bars": horizon_bars,
        "event_count": total,
        "outcome_counts": {key: counts[key] for key in (
            "failed_reentry", "held_through_horizon", "pending_insufficient_horizon"
        )},
        "completed_outcomes": completed,
        "failure_rate_percent": round(counts["failed_reentry"] / completed * 100, 2) if completed else None,
        "outcomes": outcomes,
        "controls": {
            "only_subsequent_closes_used": True,
            "future_data_beyond_partition_excluded": True,
            "incomplete_horizons_remain_pending": True,
            "break_events_must_be_partition_local": True,
            "retrospective_labels_not_forecasts": True,
            "execution_enabled": False,
        },
        "disclaimer": "Outcome labels describe what happened after historical breaks within a fixed observation horizon. They are not forecasts, probabilities of future success, or trade instructions.",
    }

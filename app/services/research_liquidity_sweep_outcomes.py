from __future__ import annotations

from collections import Counter
from math import isfinite
from typing import Any

SWEEP_OUTCOME_VERSION = "1.0.0"


def analyse_liquidity_sweep_outcomes(
    candles: list[dict[str, Any]],
    sweep_analysis: dict[str, Any],
    start_index: int,
    end_index_exclusive: int,
    horizon_bars: int = 5,
) -> dict:
    """Describe whether price later closes back through a swept reference level.

    Buy-side level reclaim: a later close exceeds the swept swing high.
    Sell-side level reclaim: a later close falls below the swept swing low.
    Only subsequent closes inside the same partition are inspected.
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
    if not isinstance(sweep_analysis, dict) or not isinstance(sweep_analysis.get("events"), list):
        raise ValueError("sweep_analysis must contain an events list.")

    outcomes: list[dict[str, Any]] = []
    counts: Counter[str] = Counter()
    for event in sweep_analysis["events"]:
        if not isinstance(event, dict):
            raise ValueError("Each sweep event must be an object.")
        index = event.get("index")
        if isinstance(index, bool) or not isinstance(index, int) or not start_index <= index < end_index_exclusive:
            raise ValueError("Every sweep event must belong to the scored partition.")
        side = event.get("swept_side")
        if side not in ("buy_side", "sell_side"):
            raise ValueError("Sweep event swept_side must be buy_side or sell_side.")
        try:
            level = float(event["reference_level"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Sweep event must contain a numeric reference_level.") from exc
        if not isfinite(level) or level <= 0:
            raise ValueError("Reference level must be finite and positive.")

        available = min(horizon_bars, end_index_exclusive - index - 1)
        observed = candles[index + 1:index + 1 + available]
        closes: list[dict[str, Any]] = []
        max_excursion = 0.0
        reclaimed_at = None
        for offset, candle in enumerate(observed, start=1):
            if not isinstance(candle, dict):
                raise ValueError("Outcome candles must be objects.")
            try:
                close = float(candle["close"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("Outcome candle close must be numeric.") from exc
            if not isfinite(close) or close <= 0:
                raise ValueError("Outcome candle close must be finite and positive.")
            excursion = (close - level) if side == "buy_side" else (level - close)
            max_excursion = max(max_excursion, excursion)
            item = {
                "bars_after_event": offset,
                "timestamp": candle.get("timestamp"),
                "close": close,
            }
            closes.append(item)
            if reclaimed_at is None and (
                (side == "buy_side" and close > level)
                or (side == "sell_side" and close < level)
            ):
                reclaimed_at = item

        complete = available == horizon_bars
        if reclaimed_at is not None:
            outcome = "level_reclaimed"
        elif complete:
            outcome = "level_not_reclaimed"
        else:
            outcome = "pending_insufficient_horizon"
        counts[outcome] += 1
        outcomes.append({
            "event_index": index,
            "event_timestamp": event.get("timestamp"),
            "event": event.get("event"),
            "swept_side": side,
            "reference_level": level,
            "horizon_bars": horizon_bars,
            "bars_observed": available,
            "horizon_complete": complete,
            "outcome": outcome,
            "reclaim_timestamp": reclaimed_at["timestamp"] if reclaimed_at else None,
            "reclaim_bars_after_event": reclaimed_at["bars_after_event"] if reclaimed_at else None,
            "max_close_excursion_away_from_level": round(max(0.0, max_excursion), 10),
            "final_observed_close": closes[-1]["close"] if closes else None,
        })

    completed = counts["level_reclaimed"] + counts["level_not_reclaimed"]
    return {
        "version": SWEEP_OUTCOME_VERSION,
        "status": "ready" if outcomes else "no_sweep_events",
        "horizon_bars": horizon_bars,
        "event_count": len(outcomes),
        "outcome_counts": {
            key: counts[key] for key in (
                "level_reclaimed", "level_not_reclaimed", "pending_insufficient_horizon"
            )
        },
        "completed_outcomes": completed,
        "reclaim_rate_percent": round(counts["level_reclaimed"] / completed * 100, 2) if completed else None,
        "outcomes": outcomes,
        "controls": {
            "only_subsequent_closes_used": True,
            "future_data_beyond_partition_excluded": True,
            "incomplete_horizons_remain_pending": True,
            "events_must_be_partition_local": True,
            "reclaim_definition_is_side_specific": True,
            "execution_enabled": False,
        },
        "limitations": "A level reclaim is a retrospective close-based label. It does not identify order flow, actual stop execution, or the cause of subsequent price movement.",
        "disclaimer": "These fixed-horizon labels describe historical observations only. They are not forecasts, probabilities of future outcomes, or trade instructions.",
    }

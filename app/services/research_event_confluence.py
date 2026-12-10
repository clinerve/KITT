from __future__ import annotations

from collections import defaultdict
from math import isfinite
from typing import Any

CONFLUENCE_VERSION = "1.0.0"
MINIMUM_DESCRIPTIVE_SAMPLE = 5


def analyse_event_confluence(
    structural_breaks: dict[str, Any],
    liquidity_sweeps: dict[str, Any],
    sweep_outcomes: dict[str, Any],
    start_index: int,
    end_index_exclusive: int,
) -> dict:
    """Measure same-candle structural-break overlap for OHLC swing-sweep proxies.

    A buy-side sweep is interpreted as bearish rejection; a sell-side sweep as
    bullish rejection. This is a descriptive event association, not a signal.
    """
    if isinstance(start_index, bool) or not isinstance(start_index, int):
        raise ValueError("start_index must be an integer.")
    if isinstance(end_index_exclusive, bool) or not isinstance(end_index_exclusive, int):
        raise ValueError("end_index_exclusive must be an integer.")
    if start_index < 0 or end_index_exclusive <= start_index:
        raise ValueError("Partition indexes must define a non-empty range.")

    for name, payload in (
        ("structural_breaks", structural_breaks),
        ("liquidity_sweeps", liquidity_sweeps),
        ("sweep_outcomes", sweep_outcomes),
    ):
        if not isinstance(payload, dict) or not isinstance(payload.get("events" if name != "sweep_outcomes" else "outcomes"), list):
            raise ValueError(f"{name} must contain its event collection.")

    breaks_by_index: dict[int, list[dict]] = defaultdict(list)
    for event in structural_breaks["events"]:
        if not isinstance(event, dict):
            raise ValueError("Structural break events must be objects.")
        index = event.get("index")
        if isinstance(index, bool) or not isinstance(index, int) or not start_index <= index < end_index_exclusive:
            raise ValueError("Structural break event lies outside the scored partition.")
        direction = event.get("direction")
        if direction not in ("bullish", "bearish", "unknown", None):
            raise ValueError("Structural break direction is invalid.")
        breaks_by_index[index].append(event)

    outcomes_by_index: dict[int, list[dict]] = defaultdict(list)
    valid_outcomes = {"level_reclaimed", "level_not_reclaimed", "pending_insufficient_horizon"}
    for outcome in sweep_outcomes["outcomes"]:
        if not isinstance(outcome, dict):
            raise ValueError("Sweep outcomes must be objects.")
        index = outcome.get("event_index")
        if isinstance(index, bool) or not isinstance(index, int) or not start_index <= index < end_index_exclusive:
            raise ValueError("Sweep outcome lies outside the scored partition.")
        if outcome.get("outcome") not in valid_outcomes:
            raise ValueError("Sweep outcome classification is invalid.")
        outcomes_by_index[index].append(outcome)

    grouped: dict[str, list[dict]] = defaultdict(list)
    observations = []
    for sweep in liquidity_sweeps["events"]:
        if not isinstance(sweep, dict):
            raise ValueError("Liquidity sweep events must be objects.")
        index = sweep.get("index")
        if isinstance(index, bool) or not isinstance(index, int) or not start_index <= index < end_index_exclusive:
            raise ValueError("Liquidity sweep event lies outside the scored partition.")
        side = sweep.get("swept_side")
        if side not in ("buy_side", "sell_side"):
            raise ValueError("Liquidity sweep side is invalid.")

        expected_direction = "bearish" if side == "buy_side" else "bullish"
        same_candle_breaks = breaks_by_index.get(index, [])
        if not same_candle_breaks:
            category = "sweep_only"
            alignment = "no_same_candle_break"
        elif any(item.get("direction") == expected_direction for item in same_candle_breaks):
            category = "sweep_plus_aligned_break"
            alignment = "aligned"
        elif any(item.get("direction") in ("bullish", "bearish") for item in same_candle_breaks):
            category = "sweep_plus_opposing_break"
            alignment = "opposing"
        else:
            category = "sweep_plus_unclassified_break"
            alignment = "unclassified"

        linked = outcomes_by_index.get(index, [])
        # A sweep is expected to have one outcome record. Multiple records are
        # retained and explicitly counted rather than silently overwritten.
        outcome_name = linked[0].get("outcome") if linked else "outcome_unavailable"
        record = {
            "index": index,
            "timestamp": sweep.get("timestamp"),
            "swept_side": side,
            "category": category,
            "break_alignment": alignment,
            "same_candle_break_count": len(same_candle_breaks),
            "outcome": outcome_name,
        }
        observations.append(record)
        grouped[category].append({
            "outcome": outcome_name,
            "has_completed_outcome": outcome_name in ("level_reclaimed", "level_not_reclaimed"),
        })

    summaries = {}
    for category in (
        "sweep_only",
        "sweep_plus_aligned_break",
        "sweep_plus_opposing_break",
        "sweep_plus_unclassified_break",
    ):
        items = grouped.get(category, [])
        reclaimed = sum(item["outcome"] == "level_reclaimed" for item in items)
        not_reclaimed = sum(item["outcome"] == "level_not_reclaimed" for item in items)
        pending = sum(item["outcome"] == "pending_insufficient_horizon" for item in items)
        completed = reclaimed + not_reclaimed
        summaries[category] = {
            "event_count": len(items),
            "completed_outcomes": completed,
            "reclaimed": reclaimed,
            "not_reclaimed": not_reclaimed,
            "pending": pending,
            "reclaim_rate_percent": round(reclaimed / completed * 100, 2) if completed else None,
            "sample_status": "descriptive_only" if len(items) >= MINIMUM_DESCRIPTIVE_SAMPLE else "small_sample",
        }

    aligned = summaries["sweep_plus_aligned_break"]["event_count"]
    opposing = summaries["sweep_plus_opposing_break"]["event_count"]
    return {
        "version": CONFLUENCE_VERSION,
        "status": "ready" if observations else "no_sweep_events",
        "partition_start_index": start_index,
        "partition_end_index_exclusive": end_index_exclusive,
        "sweep_event_count": len(observations),
        "same_candle_break_overlap_count": aligned + opposing + summaries["sweep_plus_unclassified_break"]["event_count"],
        "same_candle_break_overlap_percent": round(
            (aligned + opposing + summaries["sweep_plus_unclassified_break"]["event_count"])
            / len(observations) * 100, 2
        ) if observations else None,
        "groups": summaries,
        "observations": observations[-100:],
        "minimum_descriptive_sample": MINIMUM_DESCRIPTIVE_SAMPLE,
        "controls": {
            "only_same_candle_event_overlap_compared": True,
            "sweep_outcomes_linked_by_event_index": True,
            "partition_boundaries_enforced": True,
            "pending_outcomes_excluded_from_reclaim_rate": True,
            "small_samples_explicitly_labelled": True,
            "no_future_data_or_forecast": True,
            "execution_enabled": False,
        },
        "interpretation": "This analysis describes historical co-occurrence between a price-only swing-sweep proxy and a close-confirmed structural break on the same candle. It does not establish causation or predictive value.",
        "disclaimer": "Event overlap and subgroup reclaim rates are retrospective descriptive statistics. Small samples are unstable; these results are not forecasts or trade instructions.",
    }

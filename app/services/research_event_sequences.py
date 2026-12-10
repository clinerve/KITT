from __future__ import annotations

from collections import defaultdict
from typing import Any

from app.intelligence.regime import analyse_market_regime

EVENT_SEQUENCE_VERSION = "1.0.0"
DEFAULT_REGIME_LOOKBACK = 10
DEFAULT_BREAK_CONFIRMATION_BARS = 5


def analyse_event_sequences(
    candles: list[dict[str, Any]],
    structural_breaks: dict[str, Any],
    liquidity_sweeps: dict[str, Any],
    sweep_outcomes: dict[str, Any],
    start_index: int,
    end_index_exclusive: int,
    regime_lookback: int = DEFAULT_REGIME_LOOKBACK,
    break_confirmation_bars: int = DEFAULT_BREAK_CONFIRMATION_BARS,
) -> dict:
    """Describe causal regime transitions preceding sweeps and later breaks.

    Regime state at each candle uses only its prefix. The sequence report is
    retrospective: later structural breaks and fixed-horizon sweep outcomes
    are attached only after they have occurred within the same partition.
    """
    if not isinstance(candles, list):
        raise ValueError("candles must be a list.")
    if isinstance(start_index, bool) or not isinstance(start_index, int):
        raise ValueError("start_index must be an integer.")
    if isinstance(end_index_exclusive, bool) or not isinstance(end_index_exclusive, int):
        raise ValueError("end_index_exclusive must be an integer.")
    if not 0 <= start_index < end_index_exclusive <= len(candles):
        raise ValueError("Partition indexes must define a non-empty range.")
    if isinstance(regime_lookback, bool) or not isinstance(regime_lookback, int) or not 1 <= regime_lookback <= 50:
        raise ValueError("regime_lookback must be an integer between 1 and 50.")
    if isinstance(break_confirmation_bars, bool) or not isinstance(break_confirmation_bars, int) or not 1 <= break_confirmation_bars <= 50:
        raise ValueError("break_confirmation_bars must be an integer between 1 and 50.")

    inputs = (
        ("structural_breaks", structural_breaks, "events"),
        ("liquidity_sweeps", liquidity_sweeps, "events"),
        ("sweep_outcomes", sweep_outcomes, "outcomes"),
    )
    for name, payload, key in inputs:
        if not isinstance(payload, dict) or not isinstance(payload.get(key), list):
            raise ValueError(f"{name} must contain a {key} list.")

    breaks_by_index: dict[int, list[dict]] = defaultdict(list)
    for event in structural_breaks["events"]:
        if not isinstance(event, dict):
            raise ValueError("Structural break events must be objects.")
        index = event.get("index")
        if isinstance(index, bool) or not isinstance(index, int) or not start_index <= index < end_index_exclusive:
            raise ValueError("Structural break event lies outside the partition.")
        breaks_by_index[index].append(event)

    outcomes_by_index: dict[int, dict] = {}
    for outcome in sweep_outcomes["outcomes"]:
        if not isinstance(outcome, dict):
            raise ValueError("Sweep outcomes must be objects.")
        index = outcome.get("event_index")
        if isinstance(index, bool) or not isinstance(index, int) or not start_index <= index < end_index_exclusive:
            raise ValueError("Sweep outcome lies outside the partition.")
        if index in outcomes_by_index:
            raise ValueError("Duplicate sweep outcome for event index.")
        outcomes_by_index[index] = outcome

    regime_cache: dict[int, dict] = {}

    def regime_at(index: int) -> dict:
        if index not in regime_cache:
            snapshot = analyse_market_regime(candles[: index + 1])
            regime_cache[index] = {
                "regime": snapshot.get("regime") if snapshot.get("status") == "ready" else None,
                "volatility": snapshot.get("volatility") if snapshot.get("status") == "ready" else None,
            }
        return regime_cache[index]

    observations = []
    groups: dict[str, list[dict]] = defaultdict(list)
    for sweep in liquidity_sweeps["events"]:
        if not isinstance(sweep, dict):
            raise ValueError("Liquidity sweep events must be objects.")
        index = sweep.get("index")
        if isinstance(index, bool) or not isinstance(index, int) or not start_index <= index < end_index_exclusive:
            raise ValueError("Liquidity sweep event lies outside the partition.")
        side = sweep.get("swept_side")
        if side not in ("buy_side", "sell_side"):
            raise ValueError("Liquidity sweep side is invalid.")

        recent_transition = None
        transition_from = transition_to = None
        for current_index in range(max(start_index + 1, index - regime_lookback), index):
            before = regime_at(current_index - 1)
            after = regime_at(current_index)
            old_vol, new_vol = before["volatility"], after["volatility"]
            if old_vol and new_vol and old_vol != new_vol:
                recent_transition = current_index
                transition_from, transition_to = old_vol, new_vol

        subsequent_break = None
        break_end = min(end_index_exclusive, index + break_confirmation_bars + 1)
        for candidate_index in range(index + 1, break_end):
            candidates = breaks_by_index.get(candidate_index, [])
            if candidates:
                subsequent_break = candidates[0]
                break

        outcome = outcomes_by_index.get(index, {})
        outcome_label = outcome.get("outcome", "outcome_unavailable")
        break_direction = (
            subsequent_break.get("direction", "unknown")
            if subsequent_break else "no_break_in_window"
        )
        transition_label = (
            f"{transition_from}_to_{transition_to}"
            if recent_transition is not None else "no_recent_volatility_transition"
        )
        sequence_key = "|".join((
            transition_label,
            side,
            break_direction,
            outcome_label,
        ))
        record = {
            "sweep_index": index,
            "sweep_timestamp": sweep.get("timestamp"),
            "swept_side": side,
            "preceding_volatility_transition_index": recent_transition,
            "preceding_volatility_from": transition_from,
            "preceding_volatility_to": transition_to,
            "bars_from_transition_to_sweep": (
                index - recent_transition if recent_transition is not None else None
            ),
            "subsequent_break_index": (
                subsequent_break.get("index") if subsequent_break else None
            ),
            "subsequent_break_timestamp": (
                subsequent_break.get("timestamp") if subsequent_break else None
            ),
            "subsequent_break_direction": break_direction,
            "bars_from_sweep_to_break": (
                subsequent_break.get("index") - index if subsequent_break else None
            ),
            "sweep_outcome": outcome_label,
            "sequence_key": sequence_key,
        }
        observations.append(record)
        groups[sequence_key].append(record)

    summaries = []
    for key, items in sorted(groups.items()):
        summaries.append({
            "sequence": key,
            "event_count": len(items),
            "sample_status": "descriptive_only" if len(items) >= 5 else "small_sample",
            "completed_sweep_outcomes": sum(
                item["sweep_outcome"] in ("level_reclaimed", "level_not_reclaimed")
                for item in items
            ),
        })

    return {
        "version": EVENT_SEQUENCE_VERSION,
        "status": "ready" if observations else "no_sweep_events",
        "partition_start_index": start_index,
        "partition_end_index_exclusive": end_index_exclusive,
        "sweep_event_count": len(observations),
        "sequence_count": len(summaries),
        "regime_lookback_bars": regime_lookback,
        "break_confirmation_bars": break_confirmation_bars,
        "sequences": summaries,
        "observations": observations[-100:],
        "regime_snapshots_calculated": len(regime_cache),
        "controls": {
            "regime_classification_uses_prefix_only": True,
            "volatility_transition_precedes_sweep": True,
            "structural_break_must_follow_sweep": True,
            "subsequent_break_window_partition_bounded": True,
            "sweep_outcomes_linked_to_original_event": True,
            "incomplete_outcomes_retained": True,
            "small_samples_labelled": True,
            "future_data_used_for_retrospective_sequence_labels": True,
            "future_data_used_for_live_signal_generation": False,
            "execution_enabled": False,
        },
        "interpretation": "This is retrospective event sequencing. Later breaks and outcome labels are attached for research only; the complete sequence is not available at the sweep candle.",
        "disclaimer": "Historical event order does not establish causation or predictive value. Small samples are unstable; this analysis is not a forecast or trade instruction.",
    }

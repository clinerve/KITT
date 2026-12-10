from __future__ import annotations
from collections import defaultdict
from typing import Any
from app.intelligence.structure import classify_structure, detect_swing_points

STATES = ("higher_high_higher_low", "lower_high_lower_low", "mixed_structure")

def analyse_structure_transitions(candles: list[dict[str, Any]], start_index: int, end_index_exclusive: int, swing_window: int = 3) -> dict:
    """Measure confirmed structure-state transitions using no future candles."""
    if not isinstance(candles, list):
        raise ValueError("candles must be a list.")
    if isinstance(start_index, bool) or not isinstance(start_index, int):
        raise ValueError("start_index must be an integer.")
    if isinstance(end_index_exclusive, bool) or not isinstance(end_index_exclusive, int):
        raise ValueError("end_index_exclusive must be an integer.")
    if not 0 <= start_index < end_index_exclusive <= len(candles):
        raise ValueError("Partition indexes must define a non-empty range within candles.")
    if isinstance(swing_window, bool) or not isinstance(swing_window, int) or not 1 <= swing_window <= 20:
        raise ValueError("swing_window must be an integer between 1 and 20.")
    states = []
    for index in range(start_index, end_index_exclusive):
        swings = detect_swing_points(candles[:index + 1], window=swing_window)
        result = classify_structure(swings)
        state = result.get("classification") if result.get("status") == "ready" else None
        states.append(state if state in STATES else None)
    counts = defaultdict(lambda: defaultdict(int))
    durations = defaultdict(list)
    previous = run_state = None
    run_length = pairs = 0
    observations = defaultdict(int)
    for state in states:
        if state is not None:
            observations[state] += 1
        if previous is not None and state is not None:
            counts[previous][state] += 1
            pairs += 1
        if state is None:
            if run_state is not None:
                durations[run_state].append(run_length)
            run_state, run_length = None, 0
        elif state == run_state:
            run_length += 1
        else:
            if run_state is not None:
                durations[run_state].append(run_length)
            run_state, run_length = state, 1
        previous = state
    if run_state is not None:
        durations[run_state].append(run_length)
    matrix, duration_summary = {}, {}
    for source in STATES:
        row = counts[source]
        total = sum(row.values())
        matrix[source] = {
            "observations": total,
            "transitions": {
                target: {
                    "count": row[target],
                    "frequency_percent": round(row[target] / total * 100, 2) if total else None
                } for target in STATES
            },
            "sample_status": "descriptive_only" if total >= 5 else "small_sample"
        }
        values = sorted(durations[source])
        n, mid = len(values), len(values) // 2
        duration_summary[source] = {
            "completed_runs": n,
            "mean_bars": round(sum(values) / n, 2) if n else None,
            "median_bars": (values[mid] if n % 2 else (values[mid - 1] + values[mid]) / 2) if n else None,
            "maximum_bars": max(values) if values else None
        }
    classified = sum(value is not None for value in states)
    return {
        "version": "1.0.0",
        "status": "ready" if pairs else "insufficient_data",
        "partition_start_index": start_index,
        "partition_end_index_exclusive": end_index_exclusive,
        "scored_candles": len(states),
        "classified_candles": classified,
        "unclassified_candles": len(states) - classified,
        "valid_adjacent_pairs": pairs,
        "state_observations": {state: observations[state] for state in STATES if observations[state]},
        "transition_matrix": matrix,
        "duration_by_structure": duration_summary,
        "swing_confirmation_window": swing_window,
        "controls": {
            "uses_only_current_and_prior_candles": True,
            "unconfirmed_future_pivots_excluded": True,
            "transitions_cross_partition_boundaries": False,
            "warmup_candles_counted_as_scored_observations": False,
            "frequencies_are_descriptive_not_predictive": True,
            "execution_enabled": False
        },
        "disclaimer": "Confirmed structure transitions are descriptive historical observations, not forecasts or trade instructions."
    }

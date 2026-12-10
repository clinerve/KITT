from __future__ import annotations
from collections import defaultdict
from typing import Any
from app.intelligence.regime import analyse_market_regime

TRANSITION_ANALYSIS_VERSION = "1.0.0"
DEFAULT_LOOKBACK = 100
MINIMUM_TRANSITIONS_FOR_DESCRIPTIVE_RATE = 5
VOLATILITY_STATES = ("low", "normal", "high")


def _summarize_state_transitions(states: list[str | None], categories: tuple[str, ...]) -> tuple[dict, dict, int]:
    counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    observations: dict[str, int] = defaultdict(int)
    durations: dict[str, list[int]] = defaultdict(list)
    pairs = 0
    previous = run_state = None
    run_length = 0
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
    for source in categories:
        row = counts.get(source, {})
        total = sum(row.values())
        matrix[source] = {
            "observations": total,
            "transitions": {
                target: {
                    "count": row.get(target, 0),
                    "frequency_percent": round(row.get(target, 0) / total * 100, 2) if total else None,
                }
                for target in categories
            },
            "sample_status": "descriptive_only" if total >= MINIMUM_TRANSITIONS_FOR_DESCRIPTIVE_RATE else "small_sample",
        }
        values = sorted(durations.get(source, []))
        n, middle = len(values), len(values) // 2
        median = (values[middle] if n % 2 else (values[middle - 1] + values[middle]) / 2) if n else None
        duration_summary[source] = {
            "completed_runs": n,
            "mean_bars": round(sum(values) / n, 2) if n else None,
            "median_bars": median,
            "maximum_bars": max(values) if values else None,
        }
    return matrix, duration_summary, pairs


def analyse_regime_transitions(candles: list[dict[str, Any]], start_index: int, end_index_exclusive: int, lookback: int = DEFAULT_LOOKBACK) -> dict:
    """Describe regime changes strictly inside one scored partition."""
    if not isinstance(candles, list):
        raise ValueError("candles must be a list.")
    if isinstance(start_index, bool) or not isinstance(start_index, int):
        raise ValueError("start_index must be an integer.")
    if isinstance(end_index_exclusive, bool) or not isinstance(end_index_exclusive, int):
        raise ValueError("end_index_exclusive must be an integer.")
    if not 0 <= start_index < end_index_exclusive <= len(candles):
        raise ValueError("Partition indexes must define a non-empty range within candles.")
    if isinstance(lookback, bool) or not isinstance(lookback, int) or not 50 <= lookback <= 1000:
        raise ValueError("lookback must be an integer between 50 and 1000.")
    timestamps = []
    for candle in candles:
        if not isinstance(candle, dict) or not candle.get("timestamp"):
            raise ValueError("Every candle requires a timestamp.")
        timestamps.append(str(candle["timestamp"]))
    if timestamps != sorted(timestamps) or len(set(timestamps)) != len(timestamps):
        raise ValueError("Candle timestamps must be unique and strictly increasing.")

    states, volatility_states, unknown = [], [], 0
    for index in range(start_index, end_index_exclusive):
        history = candles[max(0, index - lookback + 1):index + 1]
        state = None
        volatility = None
        if len(history) < 50:
            pass
        else:
            result = analyse_market_regime(history)
            state = result.get("regime") if result.get("status") == "ready" else None
            volatility = result.get("volatility") if result.get("status") == "ready" else None
            if state not in {"trending", "ranging", "transitional"}:
                state = None
            if volatility not in VOLATILITY_STATES:
                volatility = None
        states.append(state)
        volatility_states.append(volatility)
        unknown += state is None or volatility is None

    counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    state_counts: dict[str, int] = defaultdict(int)
    durations: dict[str, list[int]] = defaultdict(list)
    pairs, previous, run_state, run_length = 0, None, None, 0
    for state in states:
        if state is not None:
            state_counts[state] += 1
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

    matrix = {}
    for source in ("trending", "ranging", "transitional"):
        row = counts.get(source, {})
        total = sum(row.values())
        matrix[source] = {
            "observations": total,
            "transitions": {
                target: {"count": row.get(target, 0),
                         "frequency_percent": round(row.get(target, 0) / total * 100, 2) if total else None}
                for target in ("trending", "ranging", "transitional")
            },
            "sample_status": "descriptive_only" if total >= MINIMUM_TRANSITIONS_FOR_DESCRIPTIVE_RATE else "small_sample",
        }
    duration_summary = {}
    for state in ("trending", "ranging", "transitional"):
        values = sorted(durations.get(state, []))
        n, middle = len(values), len(values) // 2
        median = (values[middle] if n % 2 else (values[middle - 1] + values[middle]) / 2) if n else None
        duration_summary[state] = {
            "completed_runs": n, "mean_bars": round(sum(values) / n, 2) if n else None,
            "median_bars": median, "maximum_bars": max(values) if values else None,
        }
    volatility_matrix, volatility_durations, volatility_pairs = _summarize_state_transitions(
        volatility_states, VOLATILITY_STATES
    )
    volatility_observations = {
        state: volatility_states.count(state)
        for state in VOLATILITY_STATES if state in volatility_states
    }
    return {
        "version": TRANSITION_ANALYSIS_VERSION, "status": "ready" if pairs else "insufficient_data",
        "partition_start_index": start_index, "partition_end_index_exclusive": end_index_exclusive,
        "scored_candles": len(states), "classified_candles": len(states) - unknown,
        "unclassified_candles": unknown, "valid_adjacent_pairs": pairs,
        "state_observations": dict(sorted(state_counts.items())),
        "transition_matrix": matrix, "duration_by_regime": duration_summary,
        "volatility_state_observations": volatility_observations,
        "volatility_transition_pairs": volatility_pairs,
        "volatility_transition_matrix": volatility_matrix,
        "duration_by_volatility": volatility_durations,
        "lookback_candles": lookback,
        "controls": {
            "classification_uses_current_and_prior_candles_only": True,
            "future_candles_used": False, "transitions_cross_partition_boundaries": False,
            "warmup_candles_counted_as_scored_observations": False,
            "probabilities_are_historical_frequencies_not_forecasts": True,
            "parameter_optimization_performed": False, "execution_enabled": False,
        },
        "disclaimer": "Transition percentages are descriptive historical frequencies, not forecasts or trade instructions. Small samples and changing conditions make these frequencies unstable.",
    }


def attach_regime_transitions(report: dict, symbol: str, timeframe: str, source: str, limit: int) -> dict:
    from app.services.historical_replay import _load
    _, _, _, candles = _load(symbol, timeframe, source, limit)
    sections = report.get("split", {}).get("partitions", {})
    for name, part in report.get("partitions", {}).items():
        section = sections.get(name)
        if section and part.get("status") == "completed":
            part["regime_transitions"] = analyse_regime_transitions(candles, section["start_index"], section["end_index_exclusive"])
    report["evaluation_engine_version"] = "1.6.0"
    report.setdefault("controls", {})["regime_transitions_are_partition_isolated"] = True
    report["controls"]["regime_transition_analysis_is_descriptive_only"] = True
    report["controls"]["volatility_transitions_are_partition_isolated"] = True
    return report

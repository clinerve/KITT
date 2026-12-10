from __future__ import annotations
from math import isfinite, sqrt
from typing import Any

STATISTICS_VERSION = "1.0.0"
Z_95 = 1.96


def _finite_values(values: Any) -> list[float]:
    if not isinstance(values, list):
        raise ValueError("Research outcomes must be supplied as a list.")
    result = []
    for value in values:
        if isinstance(value, bool):
            raise ValueError("Research outcomes must be numeric and finite.")
        try:
            number = float(value)
        except (TypeError, ValueError) as error:
            raise ValueError("Research outcomes must be numeric and finite.") from error
        if not isfinite(number):
            raise ValueError("Research outcomes must be numeric and finite.")
        result.append(number)
    return result


def _wilson_interval(successes: int, observations: int) -> dict | None:
    if observations == 0:
        return None
    proportion = successes / observations
    z2 = Z_95 ** 2
    denominator = 1 + z2 / observations
    centre = (proportion + z2 / (2 * observations)) / denominator
    margin = Z_95 * sqrt(
        proportion * (1 - proportion) / observations
        + z2 / (4 * observations ** 2)
    ) / denominator
    return {
        "lower_percent": round(max(0.0, centre - margin) * 100, 2),
        "upper_percent": round(min(1.0, centre + margin) * 100, 2),
        "method": "wilson_score_95_percent",
    }


def assess_research_statistics(outcomes: list[float]) -> dict:
    values = _finite_values(outcomes)
    count = len(values)
    wins = sum(value > 0 for value in values)
    losses = sum(value < 0 for value in values)
    breakeven = count - wins - losses
    mean = sum(values) / count if count else None
    if count >= 2:
        variance = sum((value - mean) ** 2 for value in values) / (count - 1)
        standard_error = sqrt(variance / count)
        mean_interval = {
            "lower": round(mean - Z_95 * standard_error, 8),
            "upper": round(mean + Z_95 * standard_error, 8),
            "method": "normal_approximation_95_percent",
        }
    else:
        mean_interval = None
    if count < 20:
        grade = "insufficient"
        interpretation = "Too few observations for a stable statistical interpretation."
    elif count < 50:
        grade = "preliminary"
        interpretation = "Preliminary evidence; uncertainty remains substantial."
    elif count < 100:
        grade = "moderate_sample"
        interpretation = "Moderate sample; assess uncertainty and regime concentration."
    else:
        grade = "larger_sample"
        interpretation = "Larger sample, but dependence and regime effects can still bias inference."
    return {
        "version": STATISTICS_VERSION,
        "observations": count,
        "wins": wins,
        "losses": losses,
        "breakeven": breakeven,
        "win_rate_percent": round(wins / count * 100, 2) if count else None,
        "win_rate_confidence_interval": _wilson_interval(wins, count),
        "average_net_pnl": round(mean, 8) if mean is not None else None,
        "average_net_pnl_confidence_interval": mean_interval,
        "sample_grade": grade,
        "interpretation": interpretation,
        "controls": {
            "confidence_level_percent": 95,
            "win_rate_interval_method": "wilson_score",
            "mean_interval_assumes_independent_observations": True,
            "future_performance_inference": False,
        },
        "limitations": [
            "The mean interval is a normal approximation and assumes independent observations.",
            "Serial dependence, overlapping market regimes and non-stationarity can make intervals too narrow.",
            "Confidence intervals describe uncertainty in this historical sample; they are not forecasts.",
        ],
    }


def assess_chronological_stability(
    outcomes: list[float], window_count: int = 4, minimum_per_window: int = 4
) -> dict:
    values = _finite_values(outcomes)
    if isinstance(window_count, bool) or not isinstance(window_count, int) or not 2 <= window_count <= 10:
        raise ValueError("window_count must be an integer between 2 and 10.")
    if isinstance(minimum_per_window, bool) or not isinstance(minimum_per_window, int) or minimum_per_window < 2:
        raise ValueError("minimum_per_window must be an integer of at least 2.")
    if len(values) < window_count * minimum_per_window:
        return {
            "status": "insufficient_data", "observations": len(values),
            "windows": [], "positive_windows": 0, "windows_required": window_count,
            "warning": "Insufficient observations to populate every chronological window.",
        }
    base, remainder = divmod(len(values), window_count)
    windows, cursor = [], 0
    for index in range(window_count):
        size = base + (1 if index < remainder else 0)
        sample = values[cursor:cursor + size]
        net = sum(sample)
        windows.append({
            "window": index + 1, "start_index": cursor,
            "end_index_exclusive": cursor + size, "observations": size,
            "net_pnl": round(net, 8), "average_net_pnl": round(net / size, 8),
            "positive_net_pnl": net > 0,
        })
        cursor += size
    positive = sum(item["positive_net_pnl"] for item in windows)
    return {
        "status": "completed", "observations": len(values), "windows": windows,
        "positive_windows": positive, "windows_required": window_count,
        "consistency_percent": round(positive / window_count * 100, 2),
        "warning": "Chronological consistency is descriptive, not proof of future stability.",
    }

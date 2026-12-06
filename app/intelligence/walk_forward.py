from math import isfinite
from typing import Any


WALK_FORWARD_VERSION = "2.0.0"


def _finite(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError("Walk-forward net_pnl values must be numeric and finite.") from error
    if not isfinite(number):
        raise ValueError("Walk-forward net_pnl values must be numeric and finite.")
    return number


def _max_drawdown(values: list[float]) -> float:
    equity = 0.0
    peak = 0.0
    maximum = 0.0
    for value in values:
        equity += value
        peak = max(peak, equity)
        maximum = max(maximum, peak - equity)
    return maximum


def _metrics(values: list[float]) -> dict:
    count = len(values)
    wins = sum(1 for value in values if value > 0)
    losses = sum(1 for value in values if value < 0)
    gross_profit = sum(value for value in values if value > 0)
    gross_loss = abs(sum(value for value in values if value < 0))
    return {
        "observations": count,
        "wins": wins,
        "losses": losses,
        "win_rate": round(wins / count, 6) if count else 0.0,
        "net_pnl": round(sum(values), 8),
        "average_net_pnl": round(sum(values) / count, 8) if count else 0.0,
        "profit_factor": round(gross_profit / gross_loss, 6) if gross_loss > 0 else None,
        "maximum_drawdown": round(_max_drawdown(values), 8),
    }


def evaluate_walk_forward(
    records: list[dict],
    development_ratio: float = 0.70,
    minimum_observations: int = 20,
    window_count: int = 3,
) -> dict:
    if not isinstance(records, list):
        raise ValueError("records must be a list.")
    if (
        isinstance(development_ratio, bool)
        or not isinstance(development_ratio, (int, float))
        or not isfinite(float(development_ratio))
        or not 0.50 <= development_ratio <= 0.90
    ):
        raise ValueError("development_ratio must be finite and between 0.50 and 0.90.")
    if (
        isinstance(minimum_observations, bool)
        or not isinstance(minimum_observations, int)
        or minimum_observations < 4
    ):
        raise ValueError("minimum_observations must be an integer of at least 4.")
    if isinstance(window_count, bool) or not isinstance(window_count, int) or not 2 <= window_count <= 10:
        raise ValueError("window_count must be an integer between 2 and 10.")

    normalized = []
    seen_ids = set()
    for index, item in enumerate(records):
        if not isinstance(item, dict):
            raise ValueError("Every walk-forward record must be an object.")
        created_at = item.get("created_at")
        if not isinstance(created_at, str) or not created_at.strip():
            raise ValueError("Every walk-forward record requires a timestamp.")
        trade_id = item.get("trade_id")
        if trade_id is not None:
            identity = str(trade_id)
            if identity in seen_ids:
                raise ValueError("Walk-forward records contain duplicate trade IDs.")
            seen_ids.add(identity)
        normalized.append((created_at, str(trade_id or index), _finite(item.get("net_pnl"))))

    normalized.sort(key=lambda item: (item[0], item[1]))
    values = [item[2] for item in normalized]
    count = len(values)

    if count < minimum_observations:
        return {
            "engine_version": WALK_FORWARD_VERSION,
            "status": "insufficient_data",
            "observations": count,
            "required_observations": minimum_observations,
            "development": _metrics(values),
            "validation": _metrics([]),
            "validation_passed": False,
            "windows": [],
            "windows_passed": 0,
            "windows_required": window_count,
            "warnings": ["The total sample is below the configured minimum."],
        }

    development_count = max(2, int(count * development_ratio))
    remaining = count - development_count
    per_window = remaining // window_count
    if per_window < 2:
        return {
            "engine_version": WALK_FORWARD_VERSION,
            "status": "insufficient_window_data",
            "observations": count,
            "required_observations": minimum_observations,
            "development": _metrics(values[:development_count]),
            "validation": _metrics([]),
            "validation_passed": False,
            "windows": [],
            "windows_passed": 0,
            "windows_required": window_count,
            "warnings": [
                f"At least {window_count * 2} post-development observations are required "
                "to populate every validation window with two observations."
            ],
        }

    development_values = values[:development_count]
    validation_values = values[development_count:development_count + per_window * window_count]
    windows = []
    cursor = development_count
    for index in range(window_count):
        end = cursor + per_window
        sample = values[cursor:end]
        metrics = _metrics(sample)
        passed = (
            metrics["observations"] >= 2
            and metrics["net_pnl"] > 0
            and metrics["average_net_pnl"] > 0
        )
        windows.append({
            "window": index + 1,
            "development_observations": cursor,
            "validation_start_index": cursor,
            "validation_end_index_exclusive": end,
            "validation": metrics,
            "passed": passed,
            "sample_sufficient": metrics["observations"] >= 2,
        })
        cursor = end

    development = _metrics(development_values)
    validation = _metrics(validation_values)
    windows_passed = sum(1 for item in windows if item["passed"])
    validation_passed = (
        development["net_pnl"] > 0
        and windows_passed == window_count
    )
    warnings = []
    if count - cursor:
        warnings.append(f"{count - cursor} trailing observations were excluded to keep windows equal-sized.")
    if development["net_pnl"] <= 0:
        warnings.append("The initial development sample did not produce positive net P/L.")
    if windows_passed < window_count:
        warnings.append("Not every sequential validation window retained positive net P/L.")

    return {
        "engine_version": WALK_FORWARD_VERSION,
        "status": "historical_validation_passed" if validation_passed else "out_of_sample_inconsistent",
        "observations": count,
        "development_ratio": development_ratio,
        "development": development,
        "validation": validation,
        "validation_passed": validation_passed,
        "windows": windows,
        "windows_passed": windows_passed,
        "windows_required": window_count,
        "consistency_rate": round(windows_passed / window_count, 6),
        "warnings": warnings,
        "explanation": (
            "The development sample and every sequential validation window were positive. "
            "This is historical evidence, not a guarantee of future results."
            if validation_passed
            else "The evidence did not remain positive across every sequential validation window."
        ),
        "promotion_status": "not_promoted",
        "controls": {
            "chronological_order": True,
            "expanding_development_history": True,
            "validation_windows_non_overlapping": True,
            "equal_sized_validation_windows": True,
            "validation_windows_used_for_parameter_tuning": False,
            "final_holdout_used_for_parameter_tuning": False,
            "execution_enabled": False,
        },
    }

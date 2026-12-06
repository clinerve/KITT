from math import isfinite
from typing import Any


RESEARCH_ENGINE_VERSION = "1.0.0"

ALLOWED_PARAMETER_TYPES = (int, float, bool, str)


def _finite_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False

    try:
        return isfinite(float(value))
    except (TypeError, ValueError):
        return False


def validate_candidate_config(config: dict) -> dict:
    if not isinstance(config, dict):
        return {
            "valid": False,
            "errors": ["Configuration must be an object."],
        }

    errors = []

    if not config:
        errors.append("Configuration cannot be empty.")

    for key, value in config.items():
        if not isinstance(key, str) or not key.strip():
            errors.append("Every parameter must have a non-empty string name.")
            continue

        if not isinstance(value, ALLOWED_PARAMETER_TYPES):
            errors.append(f"Unsupported value type for parameter '{key}'.")
            continue

        if isinstance(value, float) and not isfinite(value):
            errors.append(f"Parameter '{key}' must be finite.")

    return {
        "valid": not errors,
        "errors": errors,
        "config": config if not errors else None,
    }


def _metrics(values: list[float]) -> dict:
    count = len(values)
    wins = sum(1 for value in values if value > 0)
    losses = sum(1 for value in values if value < 0)

    gross_profit = sum(value for value in values if value > 0)
    gross_loss = abs(sum(value for value in values if value < 0))

    equity = 0.0
    peak = 0.0
    maximum_drawdown = 0.0

    for value in values:
        equity += value
        peak = max(peak, equity)
        maximum_drawdown = max(
            maximum_drawdown,
            peak - equity,
        )

    return {
        "observations": count,
        "wins": wins,
        "losses": losses,
        "win_rate": wins / count if count else 0.0,
        "net_pnl": sum(values),
        "average_net_pnl": sum(values) / count if count else 0.0,
        "profit_factor": (
            gross_profit / gross_loss
            if gross_loss > 0
            else None
        ),
        "maximum_drawdown": maximum_drawdown,
    }


def evaluate_candidate_comparison(
    baseline_run: dict,
    candidate_run: dict,
    minimum_observations: int = 30,
    minimum_improvement_percent: float = 5.0,
) -> dict:
    errors = []

    if minimum_observations < 2:
        errors.append("minimum_observations must be at least 2.")

    if not _finite_number(minimum_improvement_percent):
        errors.append("minimum_improvement_percent must be finite.")
    elif not 0 <= float(minimum_improvement_percent) <= 100:
        errors.append("minimum_improvement_percent must be between 0 and 100.")

    if not isinstance(baseline_run, dict) or not isinstance(candidate_run, dict):
        errors.append("Both research runs must be objects.")

    if errors:
        raise ValueError("; ".join(errors))

    comparable_fields = (
        "symbol",
        "timeframe",
        "dataset_fingerprint",
        "period_start",
        "period_end",
    )

    for field in comparable_fields:
        if baseline_run.get(field) != candidate_run.get(field):
            raise ValueError(
                f"Research runs are not comparable: {field} differs."
            )

    if baseline_run.get("run_type") != "baseline":
        raise ValueError("The baseline run must have run_type='baseline'.")

    if candidate_run.get("run_type") != "candidate":
        raise ValueError("The candidate run must have run_type='candidate'.")

    baseline_values = baseline_run.get("trade_results")
    candidate_values = candidate_run.get("trade_results")

    if not isinstance(baseline_values, list):
        raise ValueError("Baseline trade_results must be a list.")

    if not isinstance(candidate_values, list):
        raise ValueError("Candidate trade_results must be a list.")

    if len(baseline_values) != len(candidate_values):
        raise ValueError(
            "Baseline and candidate must contain the same number of observations."
        )

    baseline_values = [float(value) for value in baseline_values]
    candidate_values = [float(value) for value in candidate_values]

    if not all(isfinite(value) for value in baseline_values + candidate_values):
        raise ValueError("Research results must contain finite numeric values.")

    count = len(baseline_values)

    if count < minimum_observations:
        return {
            "status": "insufficient_evidence",
            "observations": count,
            "required_observations": minimum_observations,
            "promotion_recommendation": "not_eligible",
            "reason": "The research runs do not contain enough observations.",
        }

    baseline = _metrics(baseline_values)
    candidate = _metrics(candidate_values)

    baseline_average = baseline["average_net_pnl"]
    candidate_average = candidate["average_net_pnl"]

    if baseline_average > 0:
        improvement_percent = (
            (candidate_average - baseline_average)
            / abs(baseline_average)
        ) * 100
    elif candidate_average > baseline_average:
        improvement_percent = None
    else:
        improvement_percent = 0.0

    average_improved = candidate_average > baseline_average
    net_pnl_improved = candidate["net_pnl"] > baseline["net_pnl"]

    drawdown_not_worse = (
        candidate["maximum_drawdown"]
        <= baseline["maximum_drawdown"]
    )

    if improvement_percent is None:
        improvement_threshold_met = False
    else:
        improvement_threshold_met = (
            improvement_percent >= float(minimum_improvement_percent)
        )

    passed = (
        average_improved
        and net_pnl_improved
        and drawdown_not_worse
        and improvement_threshold_met
    )

    return {
        "engine_version": RESEARCH_ENGINE_VERSION,
        "status": (
            "candidate_outperformed_baseline"
            if passed
            else "candidate_not_qualified"
        ),
        "observations": count,
        "baseline": baseline,
        "candidate": candidate,
        "comparison": {
            "average_net_pnl_improvement_percent": (
                round(improvement_percent, 4)
                if improvement_percent is not None
                else None
            ),
            "average_net_pnl_improved": average_improved,
            "total_net_pnl_improved": net_pnl_improved,
            "drawdown_not_worse": drawdown_not_worse,
            "improvement_threshold_met": improvement_threshold_met,
        },
        "promotion_recommendation": (
            "eligible_for_separate_validation"
            if passed
            else "not_eligible"
        ),
        "automatic_promotion": False,
    }
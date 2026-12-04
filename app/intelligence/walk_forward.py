from math import isfinite
from typing import Any


WALK_FORWARD_VERSION = "1.0.0"


def _finite(value: Any) -> float:
    try:
        number = float(value)
        return number if isfinite(number) else 0.0
    except (TypeError, ValueError):
        return 0.0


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
        "average_net_pnl": round(
            sum(values) / count, 8
        ) if count else 0.0,
        "profit_factor": (
            round(gross_profit / gross_loss, 6)
            if gross_loss > 0
            else None
        ),
        "maximum_drawdown": round(_max_drawdown(values), 8),
    }


def evaluate_walk_forward(
    records: list[dict],
    development_ratio: float = 0.70,
    minimum_observations: int = 20,
) -> dict:
    if not 0.50 <= development_ratio <= 0.90:
        raise ValueError("development_ratio must be between 0.50 and 0.90")

    if minimum_observations < 4:
        raise ValueError("minimum_observations must be at least 4")

    ordered = sorted(
        records,
        key=lambda item: str(item.get("created_at") or ""),
    )

    values = [_finite(item.get("net_pnl")) for item in ordered]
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
        }

    split_index = int(count * development_ratio)
    split_index = max(2, min(split_index, count - 2))

    development_values = values[:split_index]
    validation_values = values[split_index:]

    development = _metrics(development_values)
    validation = _metrics(validation_values)

    validation_passed = (
        validation["observations"] >= 2
        and development["net_pnl"] > 0
        and validation["net_pnl"] > 0
        and validation["average_net_pnl"] > 0
    )

    if validation_passed:
        status = "historical_validation_passed"
        explanation = (
            "Both chronological samples have positive net P/L. "
            "This is historical evidence, not a guarantee of future results."
        )
    elif development["net_pnl"] <= 0:
        status = "development_sample_failed"
        explanation = (
            "The earlier development sample did not produce positive net P/L."
        )
    elif validation["net_pnl"] <= 0:
        status = "out_of_sample_failed"
        explanation = (
            "The later validation sample did not retain positive net P/L."
        )
    else:
        status = "inconclusive"
        explanation = (
            "The available results do not satisfy the validation conditions."
        )

    return {
        "engine_version": WALK_FORWARD_VERSION,
        "status": status,
        "observations": count,
        "development_ratio": development_ratio,
        "development": development,
        "validation": validation,
        "validation_passed": validation_passed,
        "explanation": explanation,
        "promotion_status": "not_promoted",
    }
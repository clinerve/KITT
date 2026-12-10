from __future__ import annotations

from math import isfinite


VALIDATION_ENGINE_VERSION = "1.0.0"


def _metrics(values: list[float]) -> dict:
    count = len(values)

    wins = [value for value in values if value > 0]
    losses = [value for value in values if value < 0]

    net = sum(values)
    gross_wins = sum(wins)
    gross_losses = abs(sum(losses))

    profit_factor = (
        gross_wins / gross_losses
        if gross_losses > 0
        else None
    )

    equity = 0.0
    peak = 0.0
    max_drawdown = 0.0

    for value in values:
        equity += value
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, peak - equity)

    return {
        "observations": count,
        "wins": len(wins),
        "losses": len(losses),
        "breakeven": count - len(wins) - len(losses),
        "win_rate": (
            len(wins) / count * 100 if count else 0.0
        ),
        "net_pnl": net,
        "average_net_pnl": (
            net / count if count else 0.0
        ),
        "profit_factor": profit_factor,
        "max_drawdown": max_drawdown,
    }


def evaluate_backtest_robustness(
    trades: list[dict],
    development_fraction: float = 0.70,
    minimum_validation_trades: int = 20,
) -> dict:
    if not isinstance(trades, list):
        raise ValueError("trades must be a list.")

    if not 0.50 <= development_fraction <= 0.90:
        raise ValueError(
            "development_fraction must be between 0.50 and 0.90."
        )

    if minimum_validation_trades < 1:
        raise ValueError(
            "minimum_validation_trades must be positive."
        )

    ordered = sorted(
        trades,
        key=lambda item: (
            str(item["entry_timestamp"]),
            str(item["trade_id"]),
        ),
    )

    for trade in ordered:
        gross = float(trade["gross_pnl"])
        costs = float(trade["costs"])

        if not isfinite(gross) or not isfinite(costs):
            raise ValueError("Trade results must be finite.")

        if costs < 0:
            raise ValueError("Trade costs cannot be negative.")

    count = len(ordered)
    split_index = int(count * development_fraction)

    development = ordered[:split_index]
    validation = ordered[split_index:]

    development_values = [
        float(trade["net_pnl"])
        for trade in development
    ]

    validation_values = [
        float(trade["net_pnl"])
        for trade in validation
    ]

    development_metrics = _metrics(development_values)
    validation_metrics = _metrics(validation_values)

    stress_results = {}

    for multiplier in (1.5, 2.0):
        stressed_values = [
            float(trade["gross_pnl"])
            - float(trade["costs"]) * multiplier
            for trade in ordered
        ]

        stress_results[str(multiplier)] = {
            "cost_multiplier": multiplier,
            **_metrics(stressed_values),
        }

    enough_data = (
        len(development) >= minimum_validation_trades
        and len(validation) >= minimum_validation_trades
    )

    moderate_stress = stress_results["1.5"]

    if not enough_data:
        status = "insufficient_sample"
    elif (
        validation_metrics["net_pnl"] > 0
        and moderate_stress["net_pnl"] > 0
    ):
        status = "holds_under_validation_and_moderate_cost_stress"
    else:
        status = "sensitive_to_validation_or_cost_stress"

    return {
        "engine_version": VALIDATION_ENGINE_VERSION,
        "status": status,
        "trade_count": count,
        "development_fraction": development_fraction,
        "development": development_metrics,
        "out_of_sample": validation_metrics,
        "cost_stress": stress_results,
        "automatic_promotion": False,
        "execution_enabled": False,
    }

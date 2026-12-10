from datetime import datetime, timezone
from math import isfinite
from typing import Any


RISK_ENGINE_VERSION = "1.0.0"

DEFAULT_LIMITS = {
    "max_atr_percent": 2.0,
    "max_daily_loss_r": 3.0,
    "max_drawdown_percent": 10.0,
    "max_open_risk_r": 2.0,
}


def _valid_non_negative_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False

    try:
        number = float(value)
        return isfinite(number) and number >= 0
    except (TypeError, ValueError, OverflowError):
        return False


def evaluate_risk(
    strategy_result: dict,
    portfolio_state: dict | None = None,
) -> dict:
    """
    Evaluate a strategy against research risk limits.

    R values are abstract simulation units, not money.
    This assessment does not execute orders.
    """

    portfolio_state = portfolio_state or {}

    checks = {}

    strategy_valid = isinstance(strategy_result, dict)
    metrics = (
        strategy_result.get("metrics")
        if strategy_valid
        else None
    )

    metrics_valid = isinstance(metrics, dict)

    signal = (
        strategy_result.get("signal", "no_signal")
        if strategy_valid
        else "no_signal"
    )

    atr_percent = (
        metrics.get("atr_percent")
        if metrics_valid
        else None
    )

    checks["valid_strategy_input"] = strategy_valid
    checks["valid_metrics_input"] = metrics_valid

    checks["strategy_ready"] = (
        strategy_valid
        and strategy_result.get("status") == "ready"
    )

    checks["valid_signal"] = (
    isinstance(signal, str)
    and signal in {
        "bullish_watch",
        "bearish_watch",
    }
)

    checks["paper_only"] = (
        strategy_valid
        and strategy_result.get("execution_enabled") is False
    )

    checks["valid_volatility_data"] = (
        _valid_non_negative_number(atr_percent)
        and float(atr_percent) > 0
    )

    portfolio_valid = isinstance(portfolio_state, dict)

    required_portfolio_fields = (
        "daily_loss_r",
        "drawdown_percent",
        "open_risk_r",
    )

    portfolio_values = {
        field: (
            portfolio_state.get(field)
            if portfolio_valid
            else None
        )
        for field in required_portfolio_fields
    }

    checks["portfolio_data_supplied"] = (
        portfolio_valid
        and all(
            field in portfolio_state
            for field in required_portfolio_fields
        )
    )

    checks["valid_portfolio_data"] = (
        checks["portfolio_data_supplied"]
        and all(
            _valid_non_negative_number(value)
            for value in portfolio_values.values()
        )
    )

    rejected = [
        name for name, passed in checks.items()
        if not passed
    ]

    if not rejected:
        checks["volatility_within_limit"] = (
            float(atr_percent)
            <= DEFAULT_LIMITS["max_atr_percent"]
        )

        checks["daily_loss_within_limit"] = (
            float(portfolio_values["daily_loss_r"])
            < DEFAULT_LIMITS["max_daily_loss_r"]
        )

        checks["drawdown_within_limit"] = (
            float(portfolio_values["drawdown_percent"])
            < DEFAULT_LIMITS["max_drawdown_percent"]
        )

        checks["open_risk_within_limit"] = (
            float(portfolio_values["open_risk_r"])
            <= DEFAULT_LIMITS["max_open_risk_r"]
        )

    rejected = [
        name for name, passed in checks.items()
        if not passed
    ]

    decision = (
        "approved_for_paper_research"
        if not rejected
        else "rejected"
    )

    reasons = (
        ["All configured research risk checks passed."]
        if not rejected
        else [
            f"Risk check failed: {name}"
            for name in rejected
        ]
    )

    return {
        "engine": "KITT Risk Intelligence",
        "version": RISK_ENGINE_VERSION,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "decision": decision,
        "signal": signal,
        "checks": checks,
        "limits": DEFAULT_LIMITS.copy(),
        "portfolio_state": portfolio_values,
        "rejected_checks": rejected,
        "reasons": reasons,
        "execution_enabled": False,
    }

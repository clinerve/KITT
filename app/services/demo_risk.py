
from __future__ import annotations

from app.services.demo_account import (
    get_account,
    account_metrics,
    list_demo_positions,
)


def assess_demo_position(
    account_id: str,
    symbol: str,
    direction: str,
    quantity: float,
    entry_price: float,
    stop_loss: float,
    leverage: int,
):
    account = get_account(account_id)

    if not account or not account["enabled"]:
        return {
            "approved": False,
            "reason": "No active demo account.",
            "checks": {},
        }

    metrics = account_metrics(account_id)
    checks = {}

    symbol = symbol.upper()
    direction = direction.upper()

    checks["supported_symbol"] = symbol in {
        "EURUSD",
        "XAUUSD",
    }

    checks["valid_direction"] = direction in {
        "BUY",
        "SELL",
    }

    checks["positive_quantity"] = quantity > 0
    checks["positive_entry"] = entry_price > 0
    checks["positive_stop"] = stop_loss > 0

    checks["leverage_within_ceiling"] = (
        isinstance(leverage, int)
        and 1 <= leverage <= int(account["leverage_ceiling"])
    )

    if direction == "BUY":
        checks["stop_on_correct_side"] = (
            stop_loss < entry_price
        )
    elif direction == "SELL":
        checks["stop_on_correct_side"] = (
            stop_loss > entry_price
        )
    else:
        checks["stop_on_correct_side"] = False

    if not all(checks.values()):
        return {
            "approved": False,
            "reason": "One or more validation checks failed.",
            "checks": checks,
        }

    stop_exposure = abs(
        entry_price - stop_loss
    ) * quantity

    risk_limit = (
        metrics["equity"]
        * float(account["max_position_risk_percent"])
        / 100
    )

    checks["position_risk_within_limit"] = (
        stop_exposure <= risk_limit
    )

    notional = quantity * entry_price
    margin_required = notional / leverage

    checks["margin_available"] = (
        margin_required <= metrics["free_margin"]
    )

    positions = list_demo_positions(account_id)

    same_symbol_exposure = sum(
        float(position["quantity"])
        * float(position["current_price"])
        for position in positions
        if position["symbol"] == symbol
    )

    checks["symbol_exposure_within_limit"] = (
        same_symbol_exposure + notional
        <= max(metrics["equity"] * 5, 0)
    )

    approved = all(checks.values())

    return {
        "approved": approved,
        "reason": (
            "All simulated risk checks passed."
            if approved
            else "A simulated risk limit was breached."
        ),
        "checks": checks,
        "metrics": {
            "estimated_stop_exposure": round(stop_exposure, 4),
            "maximum_position_risk": round(risk_limit, 4),
            "estimated_margin": round(margin_required, 4),
            "available_margin": metrics["free_margin"],
            "estimated_notional": round(notional, 4),
        },
    }


from __future__ import annotations

from app.services.demo_account import (
    get_account,
    account_metrics,
    list_demo_positions,
    resolve_demo_contract_size,
)


def assess_demo_position(
    account_id: str,
    symbol: str,
    direction: str,
    quantity: float,
    entry_price: float,
    stop_loss: float,
    leverage: int,
    quantity_unit: str = "UNITS",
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

    quantity_unit = str(quantity_unit or "").strip().upper()
    checks["valid_quantity_unit"] = quantity_unit in {"LOTS", "UNITS"}
    contract_size, contract_size_source = (
        resolve_demo_contract_size(symbol) if quantity_unit == "LOTS"
        else (1.0, "UNIT_QUANTITY")
    )
    effective_quantity = float(quantity) * contract_size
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
    ) * effective_quantity

    risk_limit = (
        metrics["equity"]
        * float(account["max_position_risk_percent"])
        / 100
    )

    checks["position_risk_within_limit"] = (
        stop_exposure <= risk_limit
    )

    notional = effective_quantity * entry_price
    margin_required = notional / leverage

    checks["margin_available"] = (
        margin_required <= metrics["free_margin"]
    )

    positions = list_demo_positions(account_id)

    same_symbol_exposure = sum(
        (
            float(position["quantity"])
            * (
                float(position.get("contract_size") or 1.0)
                if str(position.get("quantity_unit") or "UNITS").upper() == "LOTS"
                else 1.0
            )
        ) * float(position["current_price"])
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
            "quantity_unit": quantity_unit,
            "contract_size": contract_size,
            "contract_size_source": contract_size_source,
        },
    }

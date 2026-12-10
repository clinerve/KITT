from math import isfinite
from typing import Any

from app.execution.configuration import (
    SUPPORTED_SYMBOLS,
    SUPPORTED_TIMEFRAMES,
    SUPPORTED_ORDER_SIDES,
    SUPPORTED_ORDER_TYPES,
)


def _validate_positive_number(
    value: Any,
    field_name: str,
    errors: list[str],
) -> float | None:

    if isinstance(value, bool):
        errors.append(
            f"{field_name} must be a valid number."
        )
        return None

    if not isinstance(value, (int, float)):
        errors.append(
            f"{field_name} must be a valid number."
        )
        return None

    if not isfinite(value):
        errors.append(
            f"{field_name} must be finite."
        )
        return None

    if value <= 0:
        errors.append(
            f"{field_name} must be greater than zero."
        )
        return None

    return float(value)


def validate_order(
    order: dict,
) -> dict:

    if not isinstance(order, dict):
        return {
            "valid": False,
            "errors": ["Order must be a dictionary."],
            "order": None,
        }

    errors = []

    symbol = order.get("symbol")

    if not isinstance(symbol, str):
        errors.append("Invalid symbol.")
        symbol = ""
    else:
        symbol = symbol.strip().upper()

        if symbol not in SUPPORTED_SYMBOLS:
            errors.append("Unsupported symbol.")

    timeframe = order.get("timeframe")

    if not isinstance(timeframe, str):
        errors.append("Invalid timeframe.")
        timeframe = ""
    else:
        timeframe = timeframe.strip().upper()

        if timeframe not in SUPPORTED_TIMEFRAMES:
            errors.append("Unsupported timeframe.")

    side = order.get("side")

    if not isinstance(side, str):
        errors.append("Invalid order side.")
        side = ""
    else:
        side = side.strip().lower()

        if side not in SUPPORTED_ORDER_SIDES:
            errors.append("Unsupported order side.")

    order_type = order.get(
        "order_type",
        "market"
    )

    if not isinstance(order_type, str):
        errors.append("Invalid order type.")
        order_type = ""
    else:
        order_type = order_type.strip().lower()

        if order_type not in SUPPORTED_ORDER_TYPES:
            errors.append("Unsupported order type.")

    quantity = _validate_positive_number(
        order.get("quantity"),
        "Quantity",
        errors,
    )

    stop_loss = None

    if order.get("stop_loss") is not None:
        stop_loss = _validate_positive_number(
            order["stop_loss"],
            "Stop loss",
            errors,
        )

    take_profit = None

    if order.get("take_profit") is not None:
        take_profit = _validate_positive_number(
            order["take_profit"],
            "Take profit",
            errors,
        )

    source = order.get("source")

    if source is not None:

        if not isinstance(source, str):
            errors.append("Invalid data source.")
            source = None
        else:
            source = source.strip()

            if not source or len(source) > 100:
                errors.append("Invalid data source.")

    if errors:
        return {
            "valid": False,
            "errors": errors,
            "order": None,
        }

    normalized_order = {
        "symbol": symbol,
        "timeframe": timeframe,
        "side": side,
        "quantity": quantity,
        "order_type": order_type,
        "source": source,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
    }

    return {
        "valid": True,
        "errors": [],
        "order": normalized_order,
    }

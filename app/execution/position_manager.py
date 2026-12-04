from datetime import datetime, timezone


def create_position(
    order_id: int,
    order: dict,
    fill: dict,
) -> dict:

    if not isinstance(order_id, int) or order_id <= 0:
        raise ValueError("Invalid order ID.")

    if not isinstance(order, dict):
        raise ValueError("Invalid order.")

    if not isinstance(fill, dict):
        raise ValueError("Invalid fill.")

    quantity = float(fill["quantity"])
    entry_price = float(fill["fill_price"])

    if quantity <= 0 or entry_price <= 0:
        raise ValueError("Invalid position values.")

    return {
        "order_id": order_id,
        "symbol": order["symbol"],
        "timeframe": order["timeframe"],
        "side": order["side"],
        "quantity": quantity,
        "entry_price": entry_price,
        "stop_loss": order.get("stop_loss"),
        "take_profit": order.get("take_profit"),
        "status": "open",
        "opened_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "closed_at": None,
    }


def calculate_unrealized_pnl(
    position: dict,
    current_price: float,
) -> float:

    if position.get("status") != "open":
        raise ValueError("Position is not open.")

    if current_price <= 0:
        raise ValueError("Invalid current price.")

    entry = float(position["entry_price"])
    quantity = float(position["quantity"])

    if position["side"] == "long":
        return (current_price - entry) * quantity

    if position["side"] == "short":
        return (entry - current_price) * quantity

    raise ValueError("Invalid position side.")


def update_position(
    position: dict,
    candle: dict,
) -> dict:

    if position.get("status") != "open":
        raise ValueError("Position is not open.")

    if not isinstance(candle, dict):
        raise ValueError("Invalid candle.")

    updated = dict(position)

    updated["last_price"] = float(candle["close"])
    updated["unrealized_pnl"] = calculate_unrealized_pnl(
        position=position,
        current_price=updated["last_price"],
    )

    updated["last_updated_at"] = candle["timestamp"]

    return updated

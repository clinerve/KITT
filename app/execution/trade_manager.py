
from datetime import datetime, timezone

from app.execution.position_manager import (
    calculate_unrealized_pnl,
)


def determine_exit_reason(
    position: dict,
    candle: dict,
) -> str | None:

    if position.get("status") != "open":
        return None

    side = position["side"]

    high = float(candle["high"])
    low = float(candle["low"])

    stop_loss = position.get("stop_loss")
    take_profit = position.get("take_profit")

    if side == "long":

        stop_hit = (
            stop_loss is not None
            and low <= float(stop_loss)
        )

        target_hit = (
            take_profit is not None
            and high >= float(take_profit)
        )

    elif side == "short":

        stop_hit = (
            stop_loss is not None
            and high >= float(stop_loss)
        )

        target_hit = (
            take_profit is not None
            and low <= float(take_profit)
        )

    else:
        raise ValueError("Invalid position side.")

    # Conservative convention where both levels
    # are touched in the same OHLC candle.
    if stop_hit:
        return "stop_loss"

    if target_hit:
        return "take_profit"

    return None


def close_position(
    position: dict,
    exit_price: float,
    exit_reason: str,
    exit_timestamp: str | None = None,
    costs: float = 0.0,
) -> dict:

    if position.get("status") != "open":
        raise ValueError("Position is already closed.")

    if exit_price <= 0:
        raise ValueError("Invalid exit price.")

    if costs < 0:
        raise ValueError("Invalid simulated costs.")

    gross_pnl = calculate_unrealized_pnl(
        position=position,
        current_price=float(exit_price),
    )

    net_pnl = gross_pnl - float(costs)

    closed_at = (
        exit_timestamp
        or datetime.now(timezone.utc).isoformat()
    )

    trade = {
        "position_id": position.get("id"),
        "symbol": position["symbol"],
        "timeframe": position["timeframe"],
        "side": position["side"],
        "quantity": float(position["quantity"]),
        "entry_price": float(position["entry_price"]),
        "exit_price": float(exit_price),
        "gross_pnl": gross_pnl,
        "costs": float(costs),
        "net_pnl": net_pnl,
        "exit_reason": exit_reason,
        "opened_at": position["opened_at"],
        "closed_at": closed_at,
    }

    updated_position = dict(position)
    updated_position["status"] = "closed"
    updated_position["closed_at"] = closed_at

    return {
        "position": updated_position,
        "trade": trade,
    }

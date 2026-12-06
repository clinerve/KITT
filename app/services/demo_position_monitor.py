
from __future__ import annotations

from app.services.demo_account import (
    list_demo_positions,
    mark_simulated_position,
    close_simulated_position,
)

from app.services.activity_log import record_activity


def evaluate_position(position, current_price: float):
    direction = position["direction"]

    stop = position.get("stop_loss")
    target = position.get("target_price")

    if direction == "BUY":
        if stop is not None and current_price <= stop:
            return "STOP_REFERENCE_REACHED"

        if target is not None and current_price >= target:
            return "TARGET_REFERENCE_REACHED"

    elif direction == "SELL":
        if stop is not None and current_price >= stop:
            return "STOP_REFERENCE_REACHED"

        if target is not None and current_price <= target:
            return "TARGET_REFERENCE_REACHED"

    return None


def monitor_account_positions(
    account_id: str,
    prices: dict[str, float],
):
    positions = list_demo_positions(account_id)

    results = []

    for position in positions:
        symbol = position["symbol"]

        if symbol not in prices:
            results.append({
                "position_id": position["id"],
                "status": "NO_PRICE",
                "message": "No hypothetical price supplied.",
            })
            continue

        price = float(prices[symbol])

        if price <= 0:
            results.append({
                "position_id": position["id"],
                "status": "INVALID_PRICE",
            })
            continue

        trigger = evaluate_position(
            position,
            price,
        )

        try:
            if trigger:
                result = close_simulated_position(
                    position["id"],
                    price,
                    trigger,
                )

                record_activity(
                    category="POSITION",
                    event="SIMULATED_POSITION_CLOSED",
                    severity="SUCCESS",
                    symbol=symbol,
                    reference_id=position["id"],
                    message=trigger,
                    details=result,
                )

                results.append({
                    "position_id": position["id"],
                    "status": "CLOSED",
                    "reason": trigger,
                    "result": result,
                })

            else:
                result = mark_simulated_position(
                    position["id"],
                    price,
                )

                results.append({
                    "position_id": position["id"],
                    "status": "MARKED",
                    "result": result,
                })

        except ValueError as error:
            results.append({
                "position_id": position["id"],
                "status": "ERROR",
                "message": str(error),
            })

    return {
        "account_id": account_id,
        "positions_checked": len(positions),
        "results": results,
    }

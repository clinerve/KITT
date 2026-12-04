from app.execution.market_simulator import (
    simulate_market_price,
    validate_candle_sequence,
)


def simulate_fill(
    order: dict,
    candles: list,
    spread: float | None = None,
    slippage: float | None = None,
) -> dict:

    if not isinstance(order, dict):
        raise ValueError("Invalid order.")

    required = (
        "symbol",
        "side",
        "quantity",
    )

    for field in required:
        if field not in order:
            raise ValueError(
                f"Missing order field: {field}"
            )

    historical = validate_candle_sequence(candles)

    # The first supplied candle represents the first
    # eligible historical execution candle.
    execution_candle = historical[0]

    pricing = simulate_market_price(
        candle=execution_candle,
        symbol=order["symbol"],
        side=order["side"],
        spread=spread,
        slippage=slippage,
    )

    quantity = order["quantity"]

    if (
        isinstance(quantity, bool)
        or not isinstance(quantity, (int, float))
        or quantity <= 0
    ):
        raise ValueError("Invalid order quantity.")

    return {
        "order": dict(order),
        "fill": {
            "fill_price": pricing["fill_price"],
            "quantity": float(quantity),
            "spread": pricing["spread"],
            "slippage": pricing["slippage"],
            "candle_timestamp": pricing[
                "candle_timestamp"
            ],
            "reference_price": pricing[
                "reference_price"
            ],
        },
        "simulation_mode": "historical_paper",
    }

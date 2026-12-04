
import pytest

from app.execution.fill_engine import simulate_fill


def candles():
    return [
        {
            "timestamp": "2026-01-01T00:00:00+00:00",
            "open": 1.1000,
            "high": 1.1020,
            "low": 1.0990,
            "close": 1.1010,
        },
        {
            "timestamp": "2026-01-01T01:00:00+00:00",
            "open": 1.1010,
            "high": 1.1030,
            "low": 1.1000,
            "close": 1.1020,
        },
    ]


def order():
    return {
        "symbol": "EURUSD",
        "side": "long",
        "quantity": 1.0,
    }


def test_simulate_fill_uses_first_eligible_candle():
    result = simulate_fill(order(), candles())

    assert result["simulation_mode"] == "historical_paper"
    assert result["fill"]["candle_timestamp"] == candles()[0]["timestamp"]
    assert result["fill"]["fill_price"] > 1.1000


def test_invalid_order_is_rejected():
    with pytest.raises(ValueError):
        simulate_fill({}, candles())


def test_empty_candles_are_rejected():
    with pytest.raises(ValueError):
        simulate_fill(order(), [])


def test_invalid_quantity_is_rejected():
    invalid = order()
    invalid["quantity"] = True

    with pytest.raises(ValueError):
        simulate_fill(invalid, candles())

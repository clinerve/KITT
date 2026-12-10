import pytest

from app.execution.market_simulator import (
    validate_candle,
    validate_candle_sequence,
    get_simulation_costs,
    simulate_market_price,
)


def candle():
    return {
        "timestamp": "2026-01-01T00:00:00+00:00",
        "open": 1.1000,
        "high": 1.1020,
        "low": 1.0990,
        "close": 1.1010,
    }


def test_valid_candle():
    result = validate_candle(candle())

    assert result["open"] == 1.1000
    assert result["high"] == 1.1020


def test_invalid_candle_is_rejected():
    item = candle()
    item["high"] = 1.0

    with pytest.raises(ValueError):
        validate_candle(item)


def test_chronological_sequence():
    first = candle()
    second = candle()
    second["timestamp"] = "2026-01-01T01:00:00+00:00"

    result = validate_candle_sequence([first, second])

    assert len(result) == 2


def test_non_chronological_sequence_is_rejected():
    first = candle()
    second = candle()
    second["timestamp"] = "2025-12-31T23:00:00+00:00"

    with pytest.raises(ValueError):
        validate_candle_sequence([first, second])


def test_simulation_cost_defaults():
    result = get_simulation_costs("EURUSD")

    assert result["spread"] == pytest.approx(0.00012)
    assert result["slippage"] == pytest.approx(0.00002)


def test_invalid_simulation_cost_is_rejected():
    with pytest.raises(ValueError):
        get_simulation_costs("EURUSD", spread=-1)


def test_long_fill_is_adverse_to_midpoint():
    result = simulate_market_price(
        candle(),
        "EURUSD",
        "long",
    )

    assert result["fill_price"] > result["reference_price"]


def test_short_fill_is_adverse_to_midpoint():
    result = simulate_market_price(
        candle(),
        "EURUSD",
        "short",
    )

    assert result["fill_price"] < result["reference_price"]

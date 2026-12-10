import pytest

from app.intelligence.backtest import (
    validate_backtest_parameters,
)


def test_default_backtest_parameters():
    result = validate_backtest_parameters()

    assert result["ema_fast"] == 20
    assert result["ema_slow"] == 50
    assert result["rsi_period"] == 14
    assert result["stop_atr"] == 1.5
    assert result["target_atr"] == 2.0


def test_custom_strategy_parameters():
    result = validate_backtest_parameters({
        "ema_fast": 12,
        "ema_slow": 36,
        "rsi_period": 14,
        "atr_period": 14,
        "stop_atr": 1.5,
        "target_atr": 2.5,
    })

    assert result["ema_fast"] == 12
    assert result["ema_slow"] == 36
    assert result["target_atr"] == 2.5


def test_invalid_ema_relationship_is_rejected():
    with pytest.raises(ValueError):
        validate_backtest_parameters({
            "ema_fast": 50,
            "ema_slow": 20,
        })


def test_unknown_parameters_are_rejected():
    with pytest.raises(ValueError):
        validate_backtest_parameters({
            "unknown_parameter": 10,
        })


def test_minimum_candles_must_support_indicator_periods():
    with pytest.raises(ValueError):
        validate_backtest_parameters({
            "ema_fast": 20,
            "ema_slow": 100,
            "minimum_candles": 100,
        })

def test_boolean_strategy_parameter_is_rejected():
    with pytest.raises(ValueError):
        validate_backtest_parameters({
            "stop_atr": True,
        })
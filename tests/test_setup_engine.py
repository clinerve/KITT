import pytest

from app.services.setup_engine import build_setup


def candles_with_rising_trend(*, breakout: bool):
    candles = []
    for index in range(100):
        close = 1.0 + index * 0.0001
        if index == 99 and breakout:
            close += 0.01
        candles.append({
            "timestamp": f"2026-12-10T10:{index:02d}:00+00:00",
            "open": close - 0.0001,
            "high": close + 0.0004,
            "low": close - 0.0004,
            "close": close,
            "source": "unit-test",
        })
    return candles


def test_setup_requires_confirmed_breakout_and_quality_threshold():
    result = build_setup("EURUSD", "M5", candles_with_rising_trend(breakout=True))
    assert result["direction"] == "BUY"
    assert result["score"] >= 75
    assert result["status"] == "PENDING"
    assert result["entry_price"] is not None


def test_setup_is_withheld_without_confirmed_breakout():
    result = build_setup("EURUSD", "M5", candles_with_rising_trend(breakout=False))
    assert result["direction"] == "BUY"
    assert result["status"] == "WAIT"
    assert result["entry_price"] is None
    assert any("not confirmed a breakout" in reason for reason in result["reasoning"])


def test_setup_requires_minimum_historical_candle_count():
    with pytest.raises(ValueError, match="At least 100 candles"):
        build_setup("EURUSD", "M5", candles_with_rising_trend(breakout=True)[:99])



def test_setup_invalidation_uses_directional_stop_crossing():
    from app.services.setup_engine import setup_is_invalidated

    buy = {"direction": "BUY", "stop_loss": 1.09}
    sell = {"direction": "SELL", "stop_loss": 1.11}

    assert setup_is_invalidated(buy, 1.089)
    assert not setup_is_invalidated(buy, 1.091)
    assert setup_is_invalidated(sell, 1.111)
    assert not setup_is_invalidated(sell, 1.109)
    assert not setup_is_invalidated({"direction": "WAIT", "stop_loss": 1.1}, 1.2)

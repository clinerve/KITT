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


def test_market_data_freshness_rejects_stale_open_session_data():
    from datetime import datetime, timezone
    from app.services.setup_engine import market_data_freshness

    now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    result = market_data_freshness("2026-12-10T10:00:00Z", "M5", now)
    assert result["status"] == "stale_feed"


def test_market_data_freshness_does_not_treat_weekend_closure_as_bad_feed():
    from datetime import datetime, timezone
    from app.services.setup_engine import market_data_freshness

    # Saturday afternoon in New York: the standard FX session is closed.
    now = datetime(2026, 12, 12, 18, 0, tzinfo=timezone.utc)
    result = market_data_freshness("2026-12-11T21:00:00Z", "M5", now)
    assert result["status"] == "market_closed"


def test_market_data_freshness_rejects_future_and_malformed_timestamps():
    from datetime import datetime, timezone
    from app.services.setup_engine import market_data_freshness

    now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    assert market_data_freshness("not-a-time", "H1", now)["status"] == "invalid_timestamp"
    assert market_data_freshness("2026-12-10T13:00:00Z", "H1", now)["status"] == "future_timestamp"

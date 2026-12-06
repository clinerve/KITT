from datetime import datetime, timedelta, timezone

import pytest

from app.intelligence.regime import analyse_market_regime, classify_market_regime


def test_classifies_normal_volatility_and_ranging_market():
    indicators = {"status": "ready", "atr_14": 2.0, "ema_20": 100.0, "ema_50": 100.1}
    result = classify_market_regime(indicators, [2.0] * 20 + [2.0])
    assert result["status"] == "ready"
    assert result["volatility"] == "normal"
    assert result["regime"] == "ranging"


def test_classifies_high_volatility_and_trending_market():
    indicators = {"status": "ready", "atr_14": 4.0, "ema_20": 110.0, "ema_50": 100.0}
    result = classify_market_regime(indicators, [2.0] * 20 + [4.0])
    assert result["volatility"] == "high"
    assert result["regime"] == "trending"
    assert result["direction"] == "bullish"


def test_requires_sufficient_atr_history():
    result = classify_market_regime(
        {"status": "ready", "atr_14": 1.0, "ema_20": 2.0, "ema_50": 1.0},
        [1.0] * 10,
    )
    assert result["status"] == "insufficient_data"
    assert result["volatility"] == "unknown"


def test_rejects_invalid_baseline_period():
    with pytest.raises(ValueError, match="at least five"):
        classify_market_regime({}, [], baseline_period=2)


def _candles(count=80):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return [
        {
            "timestamp": (start + timedelta(minutes=index)).isoformat(),
            "open": 7.0,
            "high": 10.0,
            "low": 5.0,
            "close": 8.0,
        }
        for index in range(count)
    ]


def test_analyse_market_regime_returns_ready_for_valid_history():
    result = analyse_market_regime(_candles())
    assert result["status"] == "ready"
    assert result["regime"] == "ranging"
    assert result["volatility"] == "normal"
    assert result["baseline_period"] == 20


def test_analyse_market_regime_reports_insufficient_history():
    result = analyse_market_regime(_candles(30))
    assert result["status"] == "insufficient_data"
    assert result["regime"] == "unknown"


def test_analyse_market_regime_rejects_unordered_timestamps():
    candles = _candles()
    candles[10]["timestamp"] = candles[9]["timestamp"]
    with pytest.raises(ValueError, match="strictly increasing"):
        analyse_market_regime(candles)


def test_analyse_market_regime_rejects_invalid_ohlc():
    candles = _candles()
    candles[4]["high"] = 6.0
    with pytest.raises(ValueError, match="Inconsistent candle high"):
        analyse_market_regime(candles)

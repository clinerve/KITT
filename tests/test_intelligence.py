from datetime import datetime, timedelta, timezone

import pytest

from app.intelligence.indicators import (
    calculate_indicators
)

from app.intelligence.trend import (
    classify_trend
)

from app.intelligence.structure import (
    detect_swing_points,
    classify_structure
)

from app.intelligence.regime import (
    classify_market_regime
)
from app.services import intelligence as intelligence_service


def make_candles(count=150):
    candles = []

    for index in range(count):
        close = 1.1000 + index * 0.0001

        candles.append({
            "timestamp": (
                datetime(2026, 1, 1, tzinfo=timezone.utc)
                + timedelta(hours=index)
            ).isoformat(),
            "open": close - 0.00005,
            "high": close + 0.0002,
            "low": close - 0.0002,
            "close": close,
            "volume": 100
        })

    return candles


def test_indicator_engine_returns_values():
    result = calculate_indicators(
        make_candles()
    )

    assert result["status"] == "ready"
    assert result["ema_20"] > 0
    assert result["ema_50"] > 0
    assert 0 <= result["rsi_14"] <= 100
    assert result["atr_14"] > 0


def test_insufficient_candle_handling():
    result = calculate_indicators(
        make_candles(20)
    )

    assert result["status"] == "insufficient_data"


def test_trend_classification():
    indicators = {
        "status": "ready",
        "ema_20": 1.12,
        "ema_50": 1.11,
        "previous_ema_20": 1.119
    }

    result = classify_trend(indicators)

    assert result["classification"] == "bullish"


def test_swing_detection():
    candles = make_candles()

    result = detect_swing_points(
        candles,
        window=3
    )

    assert result["status"] == "ready"


def test_structure_classification():
    swings = {
        "status": "ready",
        "swing_highs": [
            {"price": 1.10},
            {"price": 1.12}
        ],
        "swing_lows": [
            {"price": 1.08},
            {"price": 1.09}
        ]
    }

    result = classify_structure(swings)

    assert result["classification"] == (
        "higher_high_higher_low"
    )


def test_market_regime():
    indicators = {
        "status": "ready",
        "atr_14": 0.001,
        "ema_20": 1.105,
        "ema_50": 1.100
    }

    result = classify_market_regime(
        indicators,
        [0.001] * 30
    )

    assert result["status"] == "ready"
    assert result["regime"] == "trending"


def test_market_regime_without_history():
    indicators = {
        "status": "ready",
        "atr_14": 0.001,
        "ema_20": 1.105,
        "ema_50": 1.100
    }

    result = classify_market_regime(
        indicators,
        [0.001] * 5
    )

    assert result["status"] == "insufficient_data"


def test_market_analysis_requests_closed_candles_by_default(monkeypatch):
    captured = {}

    def fake_load_candles(**kwargs):
        captured.update(kwargs)
        return {"candles": [], "source": kwargs.get("source")}

    monkeypatch.setattr(intelligence_service, "load_candles", fake_load_candles)

    result = intelligence_service.run_market_analysis(
        symbol="XAUUSD",
        timeframe="M5",
        source="mt5_ea:headway:test",
    )

    assert captured["closed_only"] is True
    assert result["status"] == "no_data"

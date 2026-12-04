from datetime import datetime, timedelta, timezone

from app.intelligence.research_strategy import (
    evaluate_research_strategy,
)


def make_candles(count=120):
    candles = []
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)

    for index in range(count):
        timestamp = start + timedelta(hours=index)

        candles.append({
            "timestamp": timestamp.isoformat(),
            "open": 100.0,
            "high": 100.5,
            "low": 99.5,
            "close": 100.0,
            "volume": 1000,
        })

    return candles


def parameters():
    return {
        "ema_fast": 20,
        "ema_slow": 50,
        "rsi_period": 14,
        "atr_period": 14,
        "bullish_rsi_min": 50.0,
        "bullish_rsi_max": 70.0,
        "bearish_rsi_min": 30.0,
        "bearish_rsi_max": 50.0,
        "stop_atr": 1.5,
        "target_atr": 2.0,
        "minimum_candles": 100,
    }


def test_research_strategy_returns_ready_analysis():
    result = evaluate_research_strategy(
        make_candles(),
        parameters(),
    )

    assert result["status"] == "ready"
    assert result["signal"] == "no_signal"
    assert result["execution_enabled"] is False
    assert "atr" in result["metrics"]


def test_research_strategy_rejects_insufficient_data():
    result = evaluate_research_strategy(
        make_candles(50),
        parameters(),
    )

    assert result["status"] == "insufficient_data"
    assert result["signal"] == "no_signal"


def test_research_strategy_rejects_duplicate_timestamps():
    candles = make_candles()
    candles[10]["timestamp"] = candles[9]["timestamp"]

    result = evaluate_research_strategy(
        candles,
        parameters(),
    )

    assert result["status"] == "invalid_data"

from datetime import datetime, timedelta, timezone

import pytest

from app.intelligence.structure import classify_structure, detect_swing_points


def make_candles(count=30):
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


def test_detects_confirmed_swing_points_with_confirmation_metadata():
    candles = make_candles()
    candles[8]["high"] = 15.0
    candles[8]["close"] = 9.0
    candles[18]["low"] = 2.0
    candles[18]["close"] = 7.0

    result = detect_swing_points(candles, window=2)

    high = next(item for item in result["swing_highs"] if item["index"] == 8)
    low = next(item for item in result["swing_lows"] if item["index"] == 18)
    assert high["confirmation_index"] == 10
    assert high["confirmation_timestamp"] == candles[10]["timestamp"]
    assert low["confirmation_index"] == 20
    assert low["confirmation_timestamp"] == candles[20]["timestamp"]


def test_latest_unconfirmed_candles_are_not_reported_as_swings():
    candles = make_candles()
    candles[-1]["high"] = 100.0
    candles[-1]["low"] = 0.1

    result = detect_swing_points(candles, window=3)

    assert all(point["index"] < len(candles) - 3 for point in result["swing_highs"])
    assert all(point["index"] < len(candles) - 3 for point in result["swing_lows"])
    assert len(result["swing_highs"]) == 0
    assert len(result["swing_lows"]) == 0


def test_rejects_non_increasing_timestamps():
    candles = make_candles()
    candles[5]["timestamp"] = candles[4]["timestamp"]
    with pytest.raises(ValueError, match="strictly increasing"):
        detect_swing_points(candles)


def test_rejects_inconsistent_ohlc_bounds():
    candles = make_candles()
    candles[4]["high"] = 6.0
    with pytest.raises(ValueError, match="inconsistent OHLC"):
        detect_swing_points(candles)


def test_rejects_non_finite_prices():
    candles = make_candles()
    candles[4]["close"] = float("nan")
    with pytest.raises(ValueError, match="non-finite"):
        detect_swing_points(candles)


def test_returns_insufficient_data_for_short_history():
    result = detect_swing_points(make_candles(6), window=3)
    assert result["status"] == "insufficient_data"
    assert result["swing_highs"] == []


def test_rejects_invalid_window():
    with pytest.raises(ValueError, match="positive integer"):
        detect_swing_points(make_candles(), window=0)


def test_classifies_higher_highs_and_higher_lows_as_bullish():
    swings = {
        "status": "ready",
        "swing_highs": [{"price": 10.0}, {"price": 12.0}],
        "swing_lows": [{"price": 4.0}, {"price": 5.0}],
    }
    result = classify_structure(swings)
    assert result["classification"] == "higher_high_higher_low"
    assert result["direction"] == "bullish"


def test_classifies_lower_highs_and_lower_lows_as_bearish():
    swings = {
        "status": "ready",
        "swing_highs": [{"price": 12.0}, {"price": 10.0}],
        "swing_lows": [{"price": 5.0}, {"price": 3.0}],
    }
    result = classify_structure(swings)
    assert result["classification"] == "lower_high_lower_low"
    assert result["direction"] == "bearish"


def test_mixed_or_equal_structure_is_not_directional_evidence():
    swings = {
        "status": "ready",
        "swing_highs": [{"price": 10.0}, {"price": 10.0}],
        "swing_lows": [{"price": 4.0}, {"price": 5.0}],
    }
    result = classify_structure(swings)
    assert result["classification"] == "mixed_structure"
    assert result["direction"] == "unknown"


def test_requires_two_confirmed_highs_and_lows():
    result = classify_structure({
        "status": "ready",
        "swing_highs": [{"price": 10.0}],
        "swing_lows": [{"price": 4.0}, {"price": 5.0}],
    })
    assert result["status"] == "insufficient_swings"
    assert result["direction"] == "unknown"

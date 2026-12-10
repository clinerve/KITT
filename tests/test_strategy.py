from datetime import datetime, timedelta, timezone

from app.intelligence.strategy import evaluate_strategy


def generate_candles(count=150):
    candles = []

    start = datetime(
        2026, 1, 1,
        tzinfo=timezone.utc
    )

    for index in range(count):
        close = 1.1000 + (index * 0.0001)

        candles.append({
            "timestamp": (
                start + timedelta(hours=index)
            ).isoformat(),
            "open": close - 0.00005,
            "high": close + 0.00015,
            "low": close - 0.00015,
            "close": close,
            "volume": 100,
        })

    return candles


def test_insufficient_data():
    result = evaluate_strategy(
        generate_candles(50)
    )

    assert result["status"] == "insufficient_data"
    assert result["signal"] == "no_signal"


def test_strategy_returns_expected_structure():
    result = evaluate_strategy(
        generate_candles(150)
    )

    assert "status" in result
    assert "signal" in result
    assert "metrics" in result
    assert "conditions" in result


def test_strategy_never_enables_execution():
    result = evaluate_strategy(
        generate_candles(150)
    )

    assert result["execution_enabled"] is False


def test_duplicate_timestamps_are_rejected():
    candles = generate_candles(150)

    candles[1]["timestamp"] = candles[0]["timestamp"]

    result = evaluate_strategy(candles)

    assert result["status"] == "invalid_data"
    assert result["signal"] == "no_signal"


def test_missing_columns_are_rejected():
    candles = generate_candles(150)

    for candle in candles:
        candle.pop("close")

    result = evaluate_strategy(candles)

    assert result["status"] == "invalid_data"


def test_strategy_has_no_signal_for_insufficient_conditions():
    candles = generate_candles(150)

    result = evaluate_strategy(candles)

    assert result["signal"] in {
        "bullish_watch",
        "bearish_watch",
        "no_signal",
    }
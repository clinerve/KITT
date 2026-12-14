from app.services.live_price_action import analyse_live_price_action


def candles(count=120):
    result = []
    price = 1.1
    for index in range(count):
        # Deterministic oscillating series with valid OHLC and ascending timestamps.
        close = price + ((index % 8) - 3.5) * 0.0004
        high = max(price, close) + 0.0005
        low = min(price, close) - 0.0005
        result.append({
            "timestamp": f"2026-01-{(index // 24) + 1:02d}T{(index % 24):02d}:00:00+00:00",
            "open": price,
            "high": high,
            "low": low,
            "close": close,
        })
        price = close
    return result


def test_live_price_action_excludes_latest_potentially_forming_bar():
    data = candles()
    result = analyse_live_price_action(data)

    assert result["controls"]["latest_potentially_forming_candle_excluded"] is True
    assert "newest stored candle was excluded" in result["latest_bar_policy"]
    assert result["levels"]["zone_merge_tolerance_atr"] == 0.25


def test_live_price_action_returns_insufficient_data_without_guessing():
    result = analyse_live_price_action(candles(7))

    assert result["status"] == "insufficient_data"
    assert result["recent_sweeps"] == []
    assert result["structure"]["direction"] == "unknown"


def test_live_price_action_rejects_invalid_latest_confirmed_close():
    data = candles()
    data[-2]["close"] = float("nan")

    import pytest
    with pytest.raises(ValueError):
        analyse_live_price_action(data)



def test_latest_potentially_forming_bar_cannot_change_confirmed_analysis():
    original = candles()
    altered = [dict(item) for item in original]
    altered[-1]["high"] = 99.0
    altered[-1]["low"] = 0.01
    altered[-1]["close"] = 50.0

    assert analyse_live_price_action(original) == analyse_live_price_action(altered)


def test_verified_closed_bar_is_included_in_confirmed_analysis():
    data = candles()
    for candle in data:
        candle["is_closed"] = True

    result = analyse_live_price_action(
        data,
        latest_bar_closed_verified=True,
    )

    assert result["status"] in {"ready", "partial"}
    assert result["controls"]["latest_bar_closed_verified"] is True
    assert result["controls"]["latest_potentially_forming_candle_excluded"] is False
    assert "All supplied candles were explicitly verified closed" in result["latest_bar_policy"]


def test_verified_closed_bar_mode_rejects_open_latest_candle():
    data = candles()
    for candle in data:
        candle["is_closed"] = True
    data[-1]["is_closed"] = False

    result = analyse_live_price_action(
        data,
        latest_bar_closed_verified=True,
    )

    assert result["status"] == "unverified_finality"
    assert result["controls"]["broker_execution"] is False


def test_live_price_action_records_price_gaps_without_fabricating_candles():
    data = candles()
    for candle in data:
        candle['is_closed'] = True
    previous_close = data[-2]['close']
    data[-1]['open'] = previous_close + 0.01
    data[-1]['high'] = data[-1]['open'] + 0.001
    data[-1]['low'] = data[-1]['open'] - 0.001
    data[-1]['close'] = data[-1]['open'] + 0.0005
    result = analyse_live_price_action(data, latest_bar_closed_verified=True)
    event = result['price_gaps'][-1]
    assert event['direction'] == 'bullish'
    assert event['previous_close'] == previous_close
    assert event['next_open'] == data[-1]['open']
    assert event['zone_low'] == previous_close
    assert event['zone_high'] == data[-1]['open']
    assert event['fill_state'] == 'untouched'
    assert len(data) == 120
    assert 'no synthetic candle' in event['interpretation']

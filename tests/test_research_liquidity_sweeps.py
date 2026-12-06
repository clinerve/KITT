from datetime import datetime, timedelta, timezone

import pytest

from app.services.research_liquidity_sweeps import analyse_liquidity_sweeps


def make_candles(count=14):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = []
    for index in range(count):
        rows.append({
            "timestamp": (start + timedelta(minutes=index)).isoformat(),
            "open": 10.0, "high": 10.5, "low": 9.5, "close": 10.0
        })
    return rows


def fake_swings(history, window):
    return {
        "status": "ready",
        "swing_highs": [{
            "index": 3, "price": 11.0, "confirmation_index": 5,
            "timestamp": history[3]["timestamp"],
            "confirmation_timestamp": history[5]["timestamp"]
        }],
        "swing_lows": [{
            "index": 6, "price": 9.0, "confirmation_index": 8,
            "timestamp": history[6]["timestamp"],
            "confirmation_timestamp": history[8]["timestamp"]
        }]
    }


def test_detects_buy_side_wick_sweep_and_close_back_below_level(monkeypatch):
    rows = make_candles()
    rows[10].update(high=11.4, low=9.8, close=10.8)
    monkeypatch.setattr(
        "app.services.research_liquidity_sweeps.detect_swing_points", fake_swings
    )
    result = analyse_liquidity_sweeps(rows, 9, 14, swing_window=2)
    assert result["event_count"] == 1
    assert result["events"][0]["event"] == "buy_side_sweep"
    assert result["events"][0]["reference_level"] == 11.0


def test_detects_sell_side_wick_sweep_and_close_back_above_level(monkeypatch):
    rows = make_candles()
    rows[10].update(high=10.2, low=8.6, close=9.2)
    monkeypatch.setattr(
        "app.services.research_liquidity_sweeps.detect_swing_points", fake_swings
    )
    result = analyse_liquidity_sweeps(rows, 9, 14, swing_window=2)
    assert result["event_count"] == 1
    assert result["events"][0]["event"] == "sell_side_sweep"


def test_wick_without_close_reentry_is_not_a_sweep(monkeypatch):
    rows = make_candles()
    rows[10].update(high=11.4, close=11.2)
    monkeypatch.setattr(
        "app.services.research_liquidity_sweeps.detect_swing_points", fake_swings
    )
    result = analyse_liquidity_sweeps(rows, 9, 14, swing_window=2)
    assert result["event_count"] == 0


def test_reference_level_must_be_confirmed_before_event(monkeypatch):
    rows = make_candles()
    rows[10].update(high=11.4, close=10.8)
    def unconfirmed(history, window):
        return {"status": "ready", "swing_highs": [{
            "index": 9, "price": 11.0, "confirmation_index": 10,
            "timestamp": rows[9]["timestamp"],
            "confirmation_timestamp": rows[10]["timestamp"]
        }], "swing_lows": []}
    monkeypatch.setattr(
        "app.services.research_liquidity_sweeps.detect_swing_points", unconfirmed
    )
    result = analyse_liquidity_sweeps(rows, 10, 14, swing_window=1)
    assert result["event_count"] == 0


def test_reference_level_is_counted_only_once(monkeypatch):
    rows = make_candles()
    rows[10].update(high=11.4, close=10.8)
    rows[11].update(high=11.5, close=10.7)
    monkeypatch.setattr(
        "app.services.research_liquidity_sweeps.detect_swing_points", fake_swings
    )
    result = analyse_liquidity_sweeps(rows, 9, 14, swing_window=2)
    assert result["event_count"] == 1
    assert result["consumed_reference_levels"] == 1


def test_rejects_invalid_partition_and_window():
    rows = make_candles()
    with pytest.raises(ValueError, match="Partition"):
        analyse_liquidity_sweeps(rows, -1, 4)
    with pytest.raises(ValueError, match="swing_window"):
        analyse_liquidity_sweeps(rows, 1, 4, swing_window=0)

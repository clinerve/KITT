from datetime import datetime, timedelta, timezone

import pytest

from app.services import research_structural_breaks as module


def make_candles(count=12):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = []
    for index in range(count):
        close = 10.0 if index < count - 1 else 12.0
        rows.append({
            "timestamp": (start + timedelta(minutes=index)).isoformat(),
            "open": close, "high": close + 0.5, "low": close - 0.5, "close": close
        })
    return rows


def test_detects_close_cross_of_previously_confirmed_swing_level(monkeypatch):
    rows = make_candles()
    def swings(history, window):
        highs = [{"index": 3, "price": 11.0, "confirmation_index": 5,
                  "timestamp": rows[3]["timestamp"],
                  "confirmation_timestamp": rows[5]["timestamp"]}]
        return {"status": "ready", "swing_highs": highs, "swing_lows": []}
    monkeypatch.setattr(module, "detect_swing_points", swings)
    monkeypatch.setattr(module, "classify_structure", lambda _: {
        "status": "ready", "direction": "bearish"
    })
    result = module.analyse_structural_breaks(rows, 6, 12, swing_window=2)
    assert result["event_count"] == 1
    assert result["events"][0]["event"] == "bullish_shift"
    assert result["events"][0]["index"] == 11
    assert result["controls"]["level_confirmed_before_break_candle"] is True


def test_newly_confirmed_level_cannot_break_on_same_candle(monkeypatch):
    rows = make_candles()
    def swings(history, window):
        return {"status": "ready", "swing_highs": [{
            "index": 9, "price": 11.0, "confirmation_index": 10,
            "timestamp": rows[9]["timestamp"],
            "confirmation_timestamp": rows[10]["timestamp"]
        }], "swing_lows": []}
    monkeypatch.setattr(module, "detect_swing_points", swings)
    monkeypatch.setattr(module, "classify_structure", lambda _: {
        "status": "ready", "direction": "unknown"
    })
    rows[10]["open"] = 12.0
    rows[10]["high"] = 12.5
    rows[10]["low"] = 11.5
    rows[10]["close"] = 12.0
    result = module.analyse_structural_breaks(rows, 10, 12, swing_window=1)
    assert result["event_count"] == 0


def test_context_before_partition_is_not_scored(monkeypatch):
    rows = make_candles()
    def swings(history, window):
        return {"status": "ready", "swing_highs": [{
            "index": 3, "price": 9.0, "confirmation_index": 5,
            "timestamp": rows[3]["timestamp"],
            "confirmation_timestamp": rows[5]["timestamp"]
        }], "swing_lows": []}
    monkeypatch.setattr(module, "detect_swing_points", swings)
    monkeypatch.setattr(module, "classify_structure", lambda _: {
        "status": "ready", "direction": "unknown"
    })
    result = module.analyse_structural_breaks(rows, 6, 12, swing_window=2)
    assert all(event["index"] >= 6 for event in result["events"])


def test_invalid_partition_rejected():
    with pytest.raises(ValueError, match="Partition"):
        module.analyse_structural_breaks(make_candles(), -1, 5)

from datetime import datetime, timedelta, timezone
import pytest
from app.services import research_structure_transitions as module

def make_candles(count=100):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    result = []
    price = 1.1
    for i in range(count):
        close = price + (0.0002 if (i // 10) % 2 == 0 else -0.00015)
        result.append({
            "timestamp": (start + timedelta(minutes=i)).isoformat(),
            "open": price, "high": max(price, close) + 0.0001,
            "low": min(price, close) - 0.0001, "close": close
        })
        price = close
    return result

def test_uses_only_candles_through_each_scored_index(monkeypatch):
    rows, seen = make_candles(), []
    def detector(history, window):
        seen.append(history[-1]["timestamp"])
        return {"status": "insufficient_data", "swing_highs": [], "swing_lows": []}
    monkeypatch.setattr(module, "detect_swing_points", detector)
    module.analyse_structure_transitions(rows, 40, 45)
    assert seen == [row["timestamp"] for row in rows[40:45]]

def test_partition_does_not_count_warmup_as_scored_candles(monkeypatch):
    rows = make_candles()
    def detector(history, window):
        return {"status": "ready", "swing_highs": [{"price": 1}, {"price": 2}],
                "swing_lows": [{"price": 1}, {"price": 2}]}
    monkeypatch.setattr(module, "detect_swing_points", detector)
    result = module.analyse_structure_transitions(rows, 50, 60)
    assert result["scored_candles"] == 10
    assert result["valid_adjacent_pairs"] == 9
    assert result["partition_start_index"] == 50

def test_unknown_structure_breaks_transition_sequence(monkeypatch):
    rows = make_candles()
    def detector(history, window):
        if len(history) == 52:
            return {"status": "insufficient_data", "swing_highs": [], "swing_lows": []}
        return {"status": "ready", "swing_highs": [{"price": 1}, {"price": 2}],
                "swing_lows": [{"price": 1}, {"price": 2}]}
    monkeypatch.setattr(module, "detect_swing_points", detector)
    result = module.analyse_structure_transitions(rows, 50, 55)
    assert result["valid_adjacent_pairs"] == 2
    assert result["unclassified_candles"] == 1

def test_rejects_invalid_partition_and_window():
    rows = make_candles()
    with pytest.raises(ValueError, match="range"):
        module.analyse_structure_transitions(rows, 20, 20)
    with pytest.raises(ValueError, match="between 1 and 20"):
        module.analyse_structure_transitions(rows, 20, 30, swing_window=0)

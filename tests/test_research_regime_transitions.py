from datetime import datetime, timedelta, timezone
import pytest
from app.services import research_regime_transitions as transitions


def make_candles(count=180):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows, price = [], 1.1
    for i in range(count):
        drift = 0.00004 if (i // 35) % 2 == 0 else -0.000035
        opening, close = price, price + drift
        rows.append({"timestamp": (start + timedelta(minutes=i)).isoformat(),
                     "open": opening, "high": max(opening, close)+0.0001,
                     "low": min(opening, close)-0.0001, "close": close})
        price = close
    return rows


def test_transition_rows_normalize(monkeypatch):
    rows = make_candles(120)
    labels = ["trending", "trending", "ranging", "ranging", "transitional", "trending"]
    def classify(history):
        i = int((datetime.fromisoformat(history[-1]["timestamp"]) -
                 datetime.fromisoformat(rows[0]["timestamp"])).total_seconds() // 60)
        return {"status": "ready", "regime": labels[(i-50) % len(labels)]}
    monkeypatch.setattr(transitions, "analyse_market_regime", classify)
    result = transitions.analyse_regime_transitions(rows, 50, 80)
    assert result["valid_adjacent_pairs"] == 29
    for row in result["transition_matrix"].values():
        values = [v["frequency_percent"] for v in row["transitions"].values() if v["frequency_percent"] is not None]
        if row["observations"]:
            assert sum(values) == pytest.approx(100, abs=0.02)


def test_partition_first_bar_does_not_connect_to_previous_partition(monkeypatch):
    rows = make_candles(100)
    monkeypatch.setattr(transitions, "analyse_market_regime", lambda history: {"status": "ready", "regime": "trending"})
    result = transitions.analyse_regime_transitions(rows, 70, 75)
    assert result["valid_adjacent_pairs"] == 4
    assert result["transition_matrix"]["trending"]["observations"] == 4


def test_warmup_shortfall_is_unclassified(monkeypatch):
    monkeypatch.setattr(transitions, "analyse_market_regime", lambda history: {"status": "ready", "regime": "trending"})
    result = transitions.analyse_regime_transitions(make_candles(60), 0, 10)
    assert result["unclassified_candles"] == 10
    assert result["status"] == "insufficient_data"


def test_bad_partition_and_duplicate_timestamps_rejected():
    rows = make_candles(100)
    with pytest.raises(ValueError, match="range"):
        transitions.analyse_regime_transitions(rows, 80, 80)
    rows[1]["timestamp"] = rows[0]["timestamp"]
    with pytest.raises(ValueError, match="unique"):
        transitions.analyse_regime_transitions(rows, 50, 80)


def test_classifier_receives_no_future_candles(monkeypatch):
    rows, seen = make_candles(110), []
    def classify(history):
        seen.append(history[-1]["timestamp"])
        return {"status": "ready", "regime": "ranging"}
    monkeypatch.setattr(transitions, "analyse_market_regime", classify)
    transitions.analyse_regime_transitions(rows, 70, 75)
    assert seen == [row["timestamp"] for row in rows[70:75]]



def test_volatility_transition_matrix_and_duration(monkeypatch):
    rows = make_candles(120)
    labels = ["low", "low", "normal", "high", "high", "normal"]

    def classify(history):
        i = int((datetime.fromisoformat(history[-1]["timestamp"]) -
                 datetime.fromisoformat(rows[0]["timestamp"])).total_seconds() // 60)
        return {
            "status": "ready",
            "regime": "trending",
            "volatility": labels[(i - 50) % len(labels)],
        }

    monkeypatch.setattr(transitions, "analyse_market_regime", classify)
    result = transitions.analyse_regime_transitions(rows, 50, 80)
    assert result["volatility_transition_pairs"] == 29
    for row in result["volatility_transition_matrix"].values():
        values = [
            item["frequency_percent"]
            for item in row["transitions"].values()
            if item["frequency_percent"] is not None
        ]
        if row["observations"]:
            assert sum(values) == pytest.approx(100, abs=0.02)
    assert result["duration_by_volatility"]["high"]["completed_runs"] > 0


def test_unknown_volatility_breaks_volatility_adjacency(monkeypatch):
    rows = make_candles(105)

    def classify(history):
        index = int((datetime.fromisoformat(history[-1]["timestamp"]) -
                     datetime.fromisoformat(rows[0]["timestamp"])).total_seconds() // 60)
        return {
            "status": "ready",
            "regime": "trending",
            "volatility": None if index == 52 else "normal",
        }

    monkeypatch.setattr(transitions, "analyse_market_regime", classify)
    result = transitions.analyse_regime_transitions(rows, 50, 55)
    assert result["volatility_transition_pairs"] == 2
    assert result["valid_adjacent_pairs"] == 4

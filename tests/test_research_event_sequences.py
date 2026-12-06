import pytest

from app.services import research_event_sequences as sequences


def inputs():
    candles = [{"timestamp": f"t{i}", "open": 10, "high": 11, "low": 9, "close": 10} for i in range(12)]
    breaks = {"events": [{"index": 6, "timestamp": "t6", "direction": "bearish"}]}
    sweeps = {"events": [{"index": 4, "timestamp": "t4", "swept_side": "buy_side"}]}
    outcomes = {"outcomes": [{"event_index": 4, "outcome": "level_reclaimed"}]}
    return candles, breaks, sweeps, outcomes


def test_builds_ordered_volatility_sweep_break_outcome_sequence(monkeypatch):
    candles, breaks, sweeps, outcomes = inputs()
    def classify(prefix):
        index = len(prefix) - 1
        volatility = "low" if index < 3 else "high"
        return {"status": "ready", "regime": "trending", "volatility": volatility}
    monkeypatch.setattr(sequences, "analyse_market_regime", classify)
    result = sequences.analyse_event_sequences(
        candles, breaks, sweeps, outcomes, 0, len(candles), regime_lookback=5
    )
    item = result["observations"][0]
    assert item["preceding_volatility_from"] == "low"
    assert item["preceding_volatility_to"] == "high"
    assert item["preceding_volatility_transition_index"] == 3
    assert item["subsequent_break_index"] == 6
    assert item["subsequent_break_direction"] == "bearish"
    assert item["sweep_outcome"] == "level_reclaimed"


def test_no_transition_and_no_break_are_explicit(monkeypatch):
    candles, _, sweeps, outcomes = inputs()
    monkeypatch.setattr(
        sequences, "analyse_market_regime",
        lambda prefix: {"status": "ready", "regime": "ranging", "volatility": "normal"}
    )
    result = sequences.analyse_event_sequences(
        candles, {"events": []}, sweeps, outcomes, 0, len(candles)
    )
    item = result["observations"][0]
    assert item["preceding_volatility_from"] is None
    assert item["subsequent_break_direction"] == "no_break_in_window"


def test_future_break_outside_partition_is_not_used(monkeypatch):
    candles, _, sweeps, outcomes = inputs()
    monkeypatch.setattr(
        sequences, "analyse_market_regime",
        lambda prefix: {"status": "ready", "regime": "ranging", "volatility": "normal"}
    )
    result = sequences.analyse_event_sequences(
        candles, {"events": [{"index": 8, "direction": "bullish"}]},
        sweeps, outcomes, 0, 8
    )
    assert result["observations"][0]["subsequent_break_index"] is None


def test_context_before_partition_does_not_create_transition(monkeypatch):
    candles, _, sweeps, outcomes = inputs()
    sweeps["events"][0]["index"] = 4
    monkeypatch.setattr(
        sequences, "analyse_market_regime",
        lambda prefix: {"status": "ready", "regime": "trending",
                        "volatility": "low" if len(prefix) < 4 else "high"}
    )
    result = sequences.analyse_event_sequences(
        candles, {"events": []}, sweeps, outcomes, 4, len(candles)
    )
    assert result["observations"][0]["preceding_volatility_from"] is None


def test_rejects_events_outside_partition_and_invalid_lookback():
    candles, breaks, sweeps, outcomes = inputs()
    with pytest.raises(ValueError, match="outside the partition"):
        sequences.analyse_event_sequences(
            candles, {"events": [{"index": 12, "direction": "bullish"}]},
            sweeps, outcomes, 0, 12
        )
    with pytest.raises(ValueError, match="regime_lookback"):
        sequences.analyse_event_sequences(
            candles, breaks, sweeps, outcomes, 0, 12, regime_lookback=0
        )


def test_rejects_duplicate_outcome_index():
    candles, breaks, sweeps, outcomes = inputs()
    outcomes["outcomes"].append(dict(outcomes["outcomes"][0]))
    with pytest.raises(ValueError, match="Duplicate sweep outcome"):
        sequences.analyse_event_sequences(
            candles, breaks, sweeps, outcomes, 0, 12
        )

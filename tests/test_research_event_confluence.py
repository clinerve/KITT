import pytest

from app.services.research_event_confluence import analyse_event_confluence


def payloads():
    return (
        {"events": [
            {"index": 3, "direction": "bearish"},
            {"index": 5, "direction": "bearish"},
            {"index": 7, "direction": "unknown"},
        ]},
        {"events": [
            {"index": 3, "timestamp": "t3", "swept_side": "buy_side"},
            {"index": 4, "timestamp": "t4", "swept_side": "sell_side"},
            {"index": 5, "timestamp": "t5", "swept_side": "sell_side"},
            {"index": 7, "timestamp": "t7", "swept_side": "buy_side"},
        ]},
        {"outcomes": [
            {"event_index": 3, "outcome": "level_reclaimed"},
            {"event_index": 4, "outcome": "level_not_reclaimed"},
            {"event_index": 5, "outcome": "pending_insufficient_horizon"},
            {"event_index": 7, "outcome": "level_reclaimed"},
        ]},
    )


def test_classifies_aligned_opposing_and_unclassified_same_candle_breaks():
    result = analyse_event_confluence(*payloads(), 0, 10)
    assert result["groups"]["sweep_plus_aligned_break"]["event_count"] == 1
    assert result["groups"]["sweep_plus_opposing_break"]["event_count"] == 1
    assert result["groups"]["sweep_plus_unclassified_break"]["event_count"] == 1
    assert result["groups"]["sweep_only"]["event_count"] == 1


def test_pending_observations_are_excluded_from_reclaim_rate():
    result = analyse_event_confluence(*payloads(), 0, 10)
    aligned = result["groups"]["sweep_plus_aligned_break"]
    assert aligned["pending"] == 0
    assert aligned["reclaim_rate_percent"] == 100.0
    opposing = result["groups"]["sweep_plus_opposing_break"]
    assert opposing["pending"] == 1
    assert opposing["reclaim_rate_percent"] is None


def test_small_samples_are_explicitly_labelled():
    result = analyse_event_confluence(*payloads(), 0, 10)
    assert result["groups"]["sweep_only"]["sample_status"] == "small_sample"


def test_reports_same_candle_overlap_rate():
    result = analyse_event_confluence(*payloads(), 0, 10)
    assert result["sweep_event_count"] == 4
    assert result["same_candle_break_overlap_count"] == 3
    assert result["same_candle_break_overlap_percent"] == 75.0


def test_rejects_break_event_outside_partition():
    breaks, sweeps, outcomes = payloads()
    breaks["events"].append({"index": 10, "direction": "bullish"})
    with pytest.raises(ValueError, match="outside the scored partition"):
        analyse_event_confluence(breaks, sweeps, outcomes, 0, 10)


def test_rejects_invalid_sweep_side():
    breaks, sweeps, outcomes = payloads()
    sweeps["events"][0]["swept_side"] = "unknown"
    with pytest.raises(ValueError, match="sweep side"):
        analyse_event_confluence(breaks, sweeps, outcomes, 0, 10)


def test_rejects_invalid_outcome_classification():
    breaks, sweeps, outcomes = payloads()
    outcomes["outcomes"][0]["outcome"] = "profitable"
    with pytest.raises(ValueError, match="classification"):
        analyse_event_confluence(breaks, sweeps, outcomes, 0, 10)


def test_no_events_returns_empty_descriptive_result():
    result = analyse_event_confluence(
        {"events": []}, {"events": []}, {"outcomes": []}, 0, 5
    )
    assert result["status"] == "no_sweep_events"
    assert result["same_candle_break_overlap_percent"] is None

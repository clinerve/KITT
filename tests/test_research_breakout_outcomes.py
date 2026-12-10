from datetime import datetime, timedelta, timezone

import pytest

from app.services.research_breakout_outcomes import analyse_breakout_outcomes


def candles(closes):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return [{
        "timestamp": (start + timedelta(minutes=i)).isoformat(),
        "open": close, "high": close + 1, "low": close - 1, "close": close
    } for i, close in enumerate(closes)]


def event(index=2, direction="bullish", level=10.0):
    return {"index": index, "timestamp": "t2", "event": "bullish_break",
            "direction": direction, "broken_level": level}


def test_bullish_break_fails_when_close_reenters_below_level():
    result = analyse_breakout_outcomes(
        candles([9, 9.5, 11, 10.5, 9.9, 11, 12]),
        {"events": [event()]}, 0, 7, horizon_bars=3
    )
    item = result["outcomes"][0]
    assert item["outcome"] == "failed_reentry"
    assert item["failure_bars_after_break"] == 2
    assert result["failure_rate_percent"] == 100.0


def test_bearish_break_fails_when_close_reenters_above_level():
    result = analyse_breakout_outcomes(
        candles([11, 10.5, 9, 9.5, 10.1, 9, 8]),
        {"events": [event(direction="bearish")]}, 0, 7, horizon_bars=3
    )
    assert result["outcomes"][0]["outcome"] == "failed_reentry"


def test_break_is_held_only_after_full_horizon_without_reentry():
    result = analyse_breakout_outcomes(
        candles([9, 9.5, 11, 10.2, 10.5, 11, 12]),
        {"events": [event()]}, 0, 7, horizon_bars=3
    )
    assert result["outcomes"][0]["outcome"] == "held_through_horizon"


def test_incomplete_partition_horizon_remains_pending():
    result = analyse_breakout_outcomes(
        candles([9, 9.5, 11, 10.5]),
        {"events": [event()]}, 0, 4, horizon_bars=3
    )
    assert result["outcomes"][0]["outcome"] == "pending_insufficient_horizon"
    assert result["failure_rate_percent"] is None


def test_does_not_use_candles_after_partition_boundary():
    result = analyse_breakout_outcomes(
        candles([9, 9.5, 11, 10.5, 9, 8]),
        {"events": [event()]}, 0, 4, horizon_bars=3
    )
    assert result["outcomes"][0]["outcome"] == "pending_insufficient_horizon"
    assert result["outcomes"][0]["bars_observed"] == 1


def test_rejects_event_outside_partition():
    with pytest.raises(ValueError, match="scored partition"):
        analyse_breakout_outcomes(
            candles([9, 9.5, 11, 10.5]),
            {"events": [event(index=0)]}, 1, 4
        )

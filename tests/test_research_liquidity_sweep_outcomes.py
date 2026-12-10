from datetime import datetime, timedelta, timezone

import pytest

from app.services.research_liquidity_sweep_outcomes import analyse_liquidity_sweep_outcomes


def candles(closes):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return [{
        "timestamp": (start + timedelta(minutes=i)).isoformat(),
        "open": close, "high": close + 1, "low": close - 1, "close": close
    } for i, close in enumerate(closes)]


def sweep(index=2, side="buy_side", level=10.0):
    return {
        "index": index, "timestamp": "t2",
        "event": "buy_side_sweep" if side == "buy_side" else "sell_side_sweep",
        "swept_side": side, "reference_level": level
    }


def test_buy_side_level_reclaim_uses_subsequent_close_above_level():
    result = analyse_liquidity_sweep_outcomes(
        candles([10, 10, 9.8, 9.7, 10.1, 9.5, 9.4]),
        {"events": [sweep()]}, 0, 7, horizon_bars=3
    )
    item = result["outcomes"][0]
    assert item["outcome"] == "level_reclaimed"
    assert item["reclaim_bars_after_event"] == 2
    assert result["reclaim_rate_percent"] == 100.0


def test_sell_side_level_reclaim_uses_subsequent_close_below_level():
    result = analyse_liquidity_sweep_outcomes(
        candles([10, 10, 10.2, 10.3, 9.9, 10.5, 10.6]),
        {"events": [sweep(side="sell_side")]}, 0, 7, horizon_bars=3
    )
    assert result["outcomes"][0]["outcome"] == "level_reclaimed"


def test_completed_horizon_without_reclaim_is_labelled_separately():
    result = analyse_liquidity_sweep_outcomes(
        candles([10, 10, 9.8, 9.7, 9.5, 9.4, 9.3]),
        {"events": [sweep()]}, 0, 7, horizon_bars=3
    )
    assert result["outcomes"][0]["outcome"] == "level_not_reclaimed"


def test_incomplete_horizon_remains_pending():
    result = analyse_liquidity_sweep_outcomes(
        candles([10, 10, 9.8, 9.7]),
        {"events": [sweep()]}, 0, 4, horizon_bars=3
    )
    assert result["outcomes"][0]["outcome"] == "pending_insufficient_horizon"
    assert result["reclaim_rate_percent"] is None


def test_candles_after_partition_boundary_are_not_used():
    result = analyse_liquidity_sweep_outcomes(
        candles([10, 10, 9.8, 9.7, 10.5, 10.6]),
        {"events": [sweep()]}, 0, 4, horizon_bars=3
    )
    assert result["outcomes"][0]["outcome"] == "pending_insufficient_horizon"
    assert result["outcomes"][0]["bars_observed"] == 1


def test_event_outside_partition_is_rejected():
    with pytest.raises(ValueError, match="scored partition"):
        analyse_liquidity_sweep_outcomes(
            candles([10, 10, 9.8, 9.7]),
            {"events": [sweep(index=0)]}, 1, 4
        )


def test_invalid_side_and_non_finite_level_are_rejected():
    with pytest.raises(ValueError, match="swept_side"):
        analyse_liquidity_sweep_outcomes(
            candles([10, 10, 9.8, 9.7]),
            {"events": [{**sweep(), "swept_side": "unknown"}]}, 0, 4
        )
    with pytest.raises(ValueError, match="finite and positive"):
        analyse_liquidity_sweep_outcomes(
            candles([10, 10, 9.8, 9.7]),
            {"events": [sweep(level=float("inf"))]}, 0, 4
        )


def test_rejects_invalid_horizon():
    with pytest.raises(ValueError, match="horizon_bars"):
        analyse_liquidity_sweep_outcomes(
            candles([10, 10, 9.8, 9.7]),
            {"events": [sweep()]}, 0, 4, horizon_bars=0
        )

import pytest
from datetime import datetime, timedelta, timezone

import pytest

from app.services.quick_opportunity_engine import scan_quick_opportunity


def _trend_candles(count, *, timeframe_seconds, start, base=3500.0, rising=True):
    rows = []
    step = 0.20 if rising else -0.20
    for index in range(count):
        opening = base + index * step
        close = opening + (0.15 if rising else -0.15)
        rows.append({
            "timestamp": (start + timedelta(seconds=index * timeframe_seconds)).isoformat(),
            "open": opening,
            "high": max(opening, close) + 0.05,
            "low": min(opening, close) - 0.05,
            "close": close,
            "volume": 100,
            "is_closed": 1,
        })
    return rows


def _scan(*, now=None, m1=None, m5=None, m15=None, bid=None, ask=None, age_seconds=0):
    now = now or datetime(2026, 12, 29, 10, 40, 20, tzinfo=timezone.utc)
    m1 = _trend_candles(30, timeframe_seconds=60, start=now.replace(second=0, microsecond=0)-timedelta(minutes=30)) if m1 is None else m1
    m5 = _trend_candles(30, timeframe_seconds=300, start=now.replace(minute=(now.minute//5)*5, second=0, microsecond=0)-timedelta(minutes=150)) if m5 is None else m5
    m15 = _trend_candles(30, timeframe_seconds=900, start=now.replace(minute=(now.minute//15)*15, second=0, microsecond=0)-timedelta(minutes=450)) if m15 is None else m15
    recent_high = max(row["high"] for row in m1[-3:])
    mid = recent_high + 0.10 if bid is None else (bid + ask) / 2
    bid = mid - 0.01 if bid is None else bid
    ask = mid + 0.01 if ask is None else ask
    tick_time = int((now-timedelta(seconds=age_seconds)).timestamp()*1000)
    candle_start = now.replace(second=0, microsecond=0)
    current_mid = (bid + ask) / 2
    current_candle = {
        "timestamp_msc": int(candle_start.timestamp() * 1000),
        "open": float(m1[-1]["close"]),
        "high": max(float(m1[-1]["close"]), current_mid),
        "low": min(float(m1[-1]["close"]), current_mid),
        "close": current_mid,
    }
    return scan_quick_opportunity(
        symbol="XAUUSD", m1_candles=m1, m5_candles=m5, m15_candles=m15,
        bid=bid, ask=ask, tick_time_msc=tick_time, point=0.01,
        source="mt5_ea:headway:6475712",
        current_m1_candle=current_candle, now=now,
    )


def test_quick_holds_when_forming_m1_candle_telemetry_is_missing():
    now = datetime(2026, 12, 29, 10, 40, 20, tzinfo=timezone.utc)
    m1 = _trend_candles(30, timeframe_seconds=60, start=now-timedelta(minutes=30))
    m5 = _trend_candles(30, timeframe_seconds=300, start=now-timedelta(minutes=150))
    m15 = _trend_candles(30, timeframe_seconds=900, start=now-timedelta(minutes=450))
    result = scan_quick_opportunity(
        symbol="XAUUSD", m1_candles=m1, m5_candles=m5, m15_candles=m15,
        bid=3506.09, ask=3506.11,
        tick_time_msc=int(now.timestamp()*1000), point=0.01,
        source="mt5_ea:headway:6475712", now=now,
    )
    assert result["status"] == "held"
    assert result["reason"] == "LIVE_M1_CANDLE_UNAVAILABLE"


def test_quick_uses_live_intrabar_price_before_m1_close():
    now = datetime(2026, 12, 29, 10, 40, 20, tzinfo=timezone.utc)
    result = _scan(now=now)
    assert result["status"] == "candidate"
    assert result["strategy_action"]["action"] == "BUY"
    assert result["strategy_action"]["execution_timing"] == "INTRABAR"
    assert result["signal"]["direction"] == "BUY"
    assert result["signal"]["strategy_name"] == "QUICK_INTRABAR_PRICE_ACTION"
    assert result["strategy_action"]["evidence"]["seconds_to_m1_close"] > 0
    assert result["risk_assessment"]["decision"] == "calculated_price_action"
    assert result["risk_assessment"]["execution_enabled"] is False


def test_quick_accepts_short_quote_delay_within_bridge_freshness_window():
    result = _scan(age_seconds=6)
    assert result["status"] == "candidate", result


def test_quick_deduplicates_same_intrabar_price_action_across_quote_ticks():
    now = datetime(2026, 12, 29, 10, 40, 20, tzinfo=timezone.utc)
    first = _scan(now=now)
    second = _scan(now=now, age_seconds=1)
    assert first["status"] == second["status"] == "candidate"
    assert first["signal"]["id"] == second["signal"]["id"]


def test_quick_allows_new_intrabar_action_after_price_progresses():
    now = datetime(2026, 12, 29, 10, 40, 20, tzinfo=timezone.utc)
    first = _scan(now=now)
    m1 = _trend_candles(
        30, timeframe_seconds=60,
        start=now.replace(second=0, microsecond=0)-timedelta(minutes=30),
    )
    recent_high = max(row["high"] for row in m1[-3:])
    advanced_mid = recent_high + 0.20
    second = _scan(
        now=now, m1=m1, bid=advanced_mid-0.01, ask=advanced_mid+0.01,
    )
    assert first["status"] == second["status"] == "candidate"
    assert first["signal"]["id"] != second["signal"]["id"]


def test_quick_holds_when_executable_quote_exceeds_bridge_freshness_window():
    result = _scan(age_seconds=31)
    assert result["status"] == "held"
    assert result["reason"] == "LIVE_QUOTE_TEMPORARILY_UNAVAILABLE"


def test_quick_requires_m5_and_m15_directional_agreement():
    now = datetime(2026, 12, 29, 10, 40, tzinfo=timezone.utc)
    m15 = _trend_candles(
        30, timeframe_seconds=900, start=now-timedelta(minutes=450), rising=False,
    )
    result = _scan(now=now, m15=m15)
    assert result["status"] == "held"
    assert result["reason"] == "HIGHER_TIMEFRAME_DIRECTION_NOT_ALIGNED"


def test_quick_does_not_require_retest_zone_or_closed_m1_rejection():
    now = datetime(2026, 12, 29, 10, 40, 20, tzinfo=timezone.utc)
    m1 = _trend_candles(30, timeframe_seconds=60, start=now-timedelta(minutes=30))
    # No wick rejection or multi-touch zone is constructed. A live price break
    # beyond the recent M1 range is the trigger.
    result = _scan(now=now, m1=m1)
    assert result["status"] == "candidate"
    assert result["strategy_action"]["evidence"]["m1_structure_triggered"] is True


def test_quick_holds_without_intrabar_structure_trigger():
    now = datetime(2026, 12, 29, 10, 40, 20, tzinfo=timezone.utc)
    m1 = _trend_candles(30, timeframe_seconds=60, start=now-timedelta(minutes=30))
    recent_high = max(row["high"] for row in m1[-3:])
    result = _scan(now=now, m1=m1, bid=recent_high-0.04, ask=recent_high-0.02)
    assert result["status"] == "held"
    assert result["reason"] == "INTRABAR_PRICE_HAS_NOT_CROSSED_M1_STRUCTURE"


def test_quick_rejects_incomplete_trend_context():
    now = datetime(2026, 12, 29, 10, 40, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="At least 20 M15 candles"):
        _scan(now=now, m15=[])

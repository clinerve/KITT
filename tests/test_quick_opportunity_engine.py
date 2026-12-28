from datetime import datetime, timedelta, timezone

import pytest

from app.services.quick_opportunity_engine import scan_quick_opportunity


def _candles(count, *, base=1990.0, step_seconds=60):
    start = datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc)
    rows = []
    for index in range(count):
        stamp = (start + timedelta(seconds=index * step_seconds)).isoformat()
        rows.append({
            "timestamp": stamp, "open": base, "high": base + 0.2,
            "low": base - 0.2, "close": base, "volume": 10, "is_closed": 1,
        })
    return rows


def test_quick_scanner_requires_fresh_quote():
    now = datetime(2026, 12, 28, 10, 40, tzinfo=timezone.utc)
    m1 = _candles(30)
    m5 = _candles(40, step_seconds=300)
    result = scan_quick_opportunity(
        symbol="XAUUSD", m1_candles=m1, m5_candles=m5,
        bid=1989.94, ask=1989.96,
        tick_time_msc=int((now - timedelta(seconds=10)).timestamp() * 1000),
        point=0.01, source="mt5_ea:headway:123", now=now,
    )
    assert result["status"] == "held"
    assert result["reason"] == "QUOTE_STALE"


def test_quick_scanner_rejects_unclosed_candles():
    now = datetime(2026, 12, 28, 10, 40, tzinfo=timezone.utc)
    m1 = _candles(30)
    m1[-1]["is_closed"] = 0
    with pytest.raises(ValueError, match="closed candles only"):
        scan_quick_opportunity(
            symbol="XAUUSD", m1_candles=m1, m5_candles=_candles(40, step_seconds=300),
            bid=1990.0, ask=1990.02,
            tick_time_msc=int(now.timestamp() * 1000),
            point=0.01, source="mt5_ea:headway:123", now=now,
        )


def test_quick_scanner_detects_retested_support_with_rejection_and_break():
    now = datetime(2026, 12, 28, 10, 40, tzinfo=timezone.utc)
    m5 = _candles(40, base=1991.0, step_seconds=300)
    for row in m5:
        row.update({"high": 1992.0, "low": 1990.5})
    for index in (8, 20, 32):
        m5[index]["low"] = 1989.8
    m1 = _candles(30)
    m1[-2].update({"open": 1989.8, "high": 1989.95, "low": 1989.75, "close": 1989.9})
    m1[-1].update({"open": 1989.9, "high": 1990.1, "low": 1989.70, "close": 1990.0})
    result = scan_quick_opportunity(
        symbol="XAUUSD", m1_candles=m1, m5_candles=m5,
        bid=1989.84, ask=1989.86,
        tick_time_msc=int(now.timestamp() * 1000),
        point=0.01, source="mt5_ea:headway:123", now=now,
    )
    assert result["status"] == "candidate"
    assert result["setup"]["direction"] == "BUY"
    assert result["setup"]["timeframe"] == "M1"
    assert result["setup"]["stop_loss"] < result["setup"]["entry_price"]
    assert result["risk_assessment"]["reward_risk"] >= 1.25
    assert result["risk_assessment"]["execution_enabled"] is False
    assert "LIQUIDITY_SWEEP_RECLAIM" in result["setup"]["confluences"]
    assert result["setup"]["m5_bias"] == "NEUTRAL"
    repeated = scan_quick_opportunity(
        symbol="XAUUSD", m1_candles=m1, m5_candles=m5,
        bid=1989.84, ask=1989.86,
        tick_time_msc=int(now.timestamp() * 1000),
        point=0.01, source="mt5_ea:headway:123", now=now,
    )
    assert repeated["setup"]["id"] == result["setup"]["id"]
    assert result["setup"]["expires_at"]


def test_quick_scanner_is_fail_closed_when_spread_is_excessive():
    now = datetime(2026, 12, 28, 10, 40, tzinfo=timezone.utc)
    result = scan_quick_opportunity(
        symbol="XAUUSD", m1_candles=_candles(30), m5_candles=_candles(40, step_seconds=300),
        bid=1990.0, ask=1992.0,
        tick_time_msc=int(now.timestamp() * 1000),
        point=0.01, source="mt5_ea:headway:123", now=now,
    )
    assert result["status"] == "held"
    assert result["reason"] == "SPREAD_TOO_WIDE"


def test_quick_scanner_detects_supply_displacement_and_sell_rejection():
    now = datetime(2026, 12, 28, 10, 40, tzinfo=timezone.utc)
    m5 = _candles(40, base=1991.0, step_seconds=300)
    for row in m5:
        row.update({"high": 1992.0, "low": 1990.5})
    # Keep the post-impulse retest inside the proximal half of the supply
    # zone; a full traversal through the distal edge invalidates the zone.
    for row in m5[36:]:
        row.update({"high": 1991.8, "low": 1991.0})
    m5[35].update({
        "open": 1991.0, "high": 1991.1, "low": 1988.5, "close": 1988.8,
    })
    m1 = _candles(30)
    m1[-2].update({"open": 1991.6, "high": 1991.8, "low": 1991.4, "close": 1991.7})
    m1[-1].update({"open": 1991.5, "high": 1992.0, "low": 1991.0, "close": 1991.3})
    result = scan_quick_opportunity(
        symbol="XAUUSD", m1_candles=m1, m5_candles=m5,
        bid=1991.70, ask=1991.72,
        tick_time_msc=int(now.timestamp() * 1000),
        point=0.01, source="mt5_ea:headway:123", now=now,
    )
    assert result["status"] == "candidate"
    assert result["setup"]["direction"] == "SELL"
    assert result["setup"]["zone"]["kind"] == "SUPPLY"
    assert result["setup"]["stop_loss"] > result["setup"]["entry_price"]
    assert result["risk_assessment"]["reward_risk"] >= 1.25



def test_liquidity_sweep_requires_pierce_and_reclaim():
    from app.services.quick_opportunity_engine import _liquidity_sweep

    rows = _candles(10)
    rows[-1].update({
        "open": 1990.0, "high": 1990.2, "low": 1989.5, "close": 1990.1,
    })
    assert _liquidity_sweep(rows, "BUY") is True
    rows[-1]["close"] = 1989.6
    assert _liquidity_sweep(rows, "BUY") is False


def test_displacement_supply_zone_is_discarded_after_distal_boundary_breach():
    from app.services.quick_opportunity_engine import _atr, _displacement_zones

    rows = _candles(40, base=1991.0, step_seconds=300)
    for row in rows:
        row.update({"high": 1992.0, "low": 1990.5})
    rows[35].update({
        "open": 1991.0, "high": 1991.1, "low": 1988.5, "close": 1988.8,
    })
    for row in rows[36:]:
        row.update({"high": 1992.2, "low": 1991.0})
    zones = _displacement_zones(rows, _atr(rows))
    assert not any(zone["kind"] == "SUPPLY" for zone in zones)

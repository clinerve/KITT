from datetime import datetime, timezone

import pytest

from app.services.market_sessions import get_market_session, build_market_session_policy


def _utc(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


@pytest.mark.parametrize("stamp", [
    "2026-12-12T12:00:00Z",  # Saturday
    "2026-12-13T15:00:00Z",  # Sunday before New York open
    "2026-12-12T22:00:00Z",
])
def test_weekend_is_normal_market_closure(stamp):
    session = get_market_session("EURUSD", now=_utc(stamp))
    assert session["state"] == "CLOSED"
    assert session["reason"] == "WEEKEND_CLOSURE"
    assert session["new_positions_allowed"] is False
    assert session["existing_positions_policy"] == "PRESERVE_AND_RECONCILE"
    if stamp == "2026-12-13T15:00:00Z":
        assert session["next_transition_at"] == "2026-12-13T22:00:00+00:00"


def test_friday_preclose_blocks_new_entries():
    # 16:45 New York in December (UTC-5).
    session = get_market_session("XAUUSD", now=_utc("2026-12-11T21:45:00Z"))
    assert session["state"] == "PRE_CLOSE"
    assert session["new_positions_allowed"] is False


def test_sunday_reopening_has_warmup_window():
    # 17:02 New York in December.
    session = get_market_session("EURUSD", now=_utc("2026-12-13T22:02:00Z"))
    assert session["state"] == "REOPENING"
    assert session["new_positions_allowed"] is False


def test_broker_session_override_takes_precedence_for_holiday():
    closed = get_market_session(
        "XAUUSD", now=_utc("2026-12-14T15:00:00Z"), broker_session_open=False
    )
    opened = get_market_session(
        "XAUUSD", now=_utc("2026-12-12T12:00:00Z"), broker_session_open=True
    )
    assert closed["schedule_source"] == "BROKER_SCHEDULE"
    assert closed["reason"] == "BROKER_SCHEDULED_CLOSED"
    assert opened["state"] == "OPEN"
    assert opened["new_positions_allowed"] is True


def test_reopening_requires_fresh_quotes_and_position_reconciliation():
    session = get_market_session("EURUSD", now=_utc("2026-12-14T15:00:00Z"))
    policy = build_market_session_policy(
        session, quotes_fresh=False, positions_reconciled=False
    )
    assert policy["allow_live_scanning"] is False
    assert "FRESH_QUOTES_REQUIRED" in policy["resume_blockers"]
    assert "POSITION_RECONCILIATION_REQUIRED" in policy["resume_blockers"]
    assert policy["order_submission_enabled"] is False


def test_open_market_still_requires_validated_feed_and_reconciliation():
    session = get_market_session("EURUSD", now=_utc("2026-12-14T15:00:00Z"))
    policy = build_market_session_policy(
        session, quotes_fresh=True, positions_reconciled=True
    )
    assert policy["resume_ready"] is True
    assert policy["allow_new_positions"] is True



def test_open_market_remains_blocked_until_fresh_candles_arrive():
    session = get_market_session("EURUSD", now=_utc("2026-12-14T15:00:00Z"))
    policy = build_market_session_policy(
        session, quotes_fresh=True, positions_reconciled=True, candles_fresh=False,
    )
    assert policy["allow_new_positions"] is False
    assert policy["resume_ready"] is False
    assert "FRESH_CANDLES_REQUIRED" in policy["resume_blockers"]


def test_naive_clock_and_unsupported_symbol_are_rejected():
    with pytest.raises(ValueError, match="timezone-aware"):
        get_market_session("EURUSD", now=datetime(2026, 12, 14, 15, 0))
    with pytest.raises(ValueError, match="Unsupported instrument"):
        get_market_session("GBPUSD")

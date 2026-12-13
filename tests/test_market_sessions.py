from datetime import datetime, timezone
import json
import sqlite3

import pytest

from app.services import market_sessions
from app.services.market_sessions import get_market_session, build_market_session_policy, record_market_recovery_evidence, get_market_recovery_evidence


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



def test_broker_open_does_not_bypass_friday_preclose_buffer():
    session = get_market_session(
        "EURUSD",
        now=_utc("2026-12-11T21:45:00Z"),
        broker_session_open=True,
    )
    assert session["state"] == "PRE_CLOSE"
    assert session["new_positions_allowed"] is False
    assert session["schedule_source"] == "BROKER_SCHEDULE_WITH_ESTIMATED_TRANSITION"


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



def test_market_recovery_evidence_is_persisted_per_profile_and_symbol(tmp_path, monkeypatch):
    database = tmp_path / "market-recovery.sqlite3"

    def connection():
        db = sqlite3.connect(database)
        db.row_factory = sqlite3.Row
        return db

    monkeypatch.setattr(market_sessions, "get_connection", connection)
    evidence = {
        "checked_at": "2026-12-14T15:00:00+00:00",
        "resume_ready": False,
        "quick_reconciliation_ready": True,
        "long_reconciliation_ready": False,
        "resume_blockers": ["LONG_POSITION_LEDGER_RECONCILIATION_REQUIRED"],
    }
    saved = record_market_recovery_evidence("profile-a", "EURUSD", evidence)
    assert saved["persisted"] is True

    result = get_market_recovery_evidence("profile-a", "EURUSD")
    assert result["count"] == 1
    assert result["items"][0]["evidence"] == evidence

    record_market_recovery_evidence(
        "profile-a", "EURUSD", {**evidence, "resume_ready": True, "resume_blockers": []},
    )
    record_market_recovery_evidence("profile-b", "XAUUSD", evidence)
    own = get_market_recovery_evidence("profile-a")
    assert own["count"] == 1
    assert own["items"][0]["evidence"]["resume_ready"] is True
    assert own["items"][0]["symbol"] == "EURUSD"


def test_naive_clock_and_unsupported_symbol_are_rejected():
    with pytest.raises(ValueError, match="timezone-aware"):
        get_market_session("EURUSD", now=datetime(2026, 12, 14, 15, 0))
    with pytest.raises(ValueError, match="Unsupported instrument"):
        get_market_session("GBPUSD")


def test_fx_weekly_session_boundaries_remain_new_york_local_across_dst():
    # July is EDT (UTC-4): Friday 16:45 New York is 20:45 UTC.
    friday_summer = get_market_session(
        "EURUSD", now=_utc("2026-07-10T20:45:00Z")
    )
    # Sunday 17:02 New York is 21:02 UTC during EDT.
    sunday_summer = get_market_session(
        "XAUUSD", now=_utc("2026-07-12T21:02:00Z")
    )
    monday_summer = get_market_session(
        "EURUSD", now=_utc("2026-07-13T13:00:00Z")
    )

    assert friday_summer["state"] == "PRE_CLOSE"
    assert friday_summer["new_positions_allowed"] is False
    assert sunday_summer["state"] == "REOPENING"
    assert sunday_summer["new_positions_allowed"] is False
    assert monday_summer["state"] == "OPEN"
    assert monday_summer["new_positions_allowed"] is True
    assert monday_summer["timezone"] == "America/New_York"


def test_summer_and_winter_weekly_open_use_the_same_new_york_wall_clock():
    winter = get_market_session(
        "EURUSD", now=_utc("2026-12-13T22:06:00Z")
    )
    summer = get_market_session(
        "EURUSD", now=_utc("2026-07-12T21:06:00Z")
    )

    assert winter["state"] == "OPEN"
    assert summer["state"] == "OPEN"
    assert winter["schedule_source"] == "WEEKLY_FX_BASELINE_ESTIMATE"
    assert summer["schedule_source"] == "WEEKLY_FX_BASELINE_ESTIMATE"


@pytest.mark.parametrize(
    ("stamp", "session_open", "expected_state"),
    [
        ("2026-12-14T12:00:00Z", False, "DAILY_BREAK"),
        ("2026-12-12T12:00:00Z", False, "WEEKEND_CLOSED"),
        ("2026-12-14T12:00:00Z", True, "OPEN"),
    ],
)
def test_market_director_uses_independent_mt5_session_without_quote(
    stamp, session_open, expected_state,
):
    now = _utc(stamp)
    snapshot = {
        "connected": True,
        "authenticated": True,
        # No instruments/quotes: session state must still be classifiable.
        "instruments": [],
        "market_sessions": [{
            "symbol": "EURUSD",
            "broker_symbol": "EURUSD",
            "schedule_known": True,
            "session_open": session_open,
            "server_time_msc": int(now.timestamp() * 1000),
            "symbol_trade_mode": 4,
        }],
    }
    from app.services.market_sessions import get_market_session_from_bridge

    session = get_market_session_from_bridge("EURUSD", snapshot, now=now)
    assert session["state"] == expected_state
    assert session["schedule_source"] == "MT5_SYMBOL_SESSIONS"
    assert session["new_positions_allowed"] is (expected_state == "OPEN")


def test_market_director_unknown_schedule_fails_closed():
    now = _utc("2026-12-14T12:00:00Z")
    from app.services.market_sessions import get_market_session_from_bridge

    session = get_market_session_from_bridge(
        "XAUUSD",
        {
            "connected": True,
            "authenticated": True,
            "market_sessions": [{
                "symbol": "XAUUSD", "broker_symbol": "XAUUSD",
                "schedule_known": False, "session_open": None,
                "server_time_msc": int(now.timestamp() * 1000),
            }],
        },
        now=now,
    )
    assert session["state"] == "UNKNOWN"
    assert session["new_positions_allowed"] is False


def test_market_director_disconnection_is_not_market_closure():
    now = _utc("2026-12-14T12:00:00Z")
    from app.services.market_sessions import get_market_session_from_bridge

    session = get_market_session_from_bridge(
        "EURUSD", {"connected": False, "authenticated": False}, now=now,
    )
    assert session["state"] == "DISCONNECTED"
    assert session["reason"] == "MT5_CONNECTION_NOT_VERIFIED"
    assert session["new_positions_allowed"] is False


def test_market_director_rejects_stale_broker_server_clock():
    now = _utc("2026-12-14T12:00:00Z")
    from app.services.market_sessions import get_market_session_from_bridge

    session = get_market_session_from_bridge(
        "EURUSD",
        {
            "connected": True,
            "authenticated": True,
            "market_sessions": [{
                "symbol": "EURUSD", "broker_symbol": "EURUSD",
                "schedule_known": True, "session_open": True,
                "server_time_msc": int((now.timestamp() - 600) * 1000),
            }],
        },
        now=now,
    )
    assert session["state"] == "UNKNOWN"
    assert session["reason"] == "MT5_SERVER_CLOCK_STALE"
    assert session["new_positions_allowed"] is False


def test_market_director_entry_readiness_requires_all_recovery_evidence(monkeypatch):
    from app.services import market_director

    now = _utc("2026-12-14T12:00:00Z")
    monkeypatch.setattr(
        market_director, "get_market_session_from_bridge",
        lambda symbol, bridge, now=None: {
            "symbol": symbol, "state": "OPEN", "reason": "BROKER_SYMBOL_SESSION_OPEN",
            "existing_positions_policy": "NORMAL_RISK_MANAGEMENT",
        },
    )
    monkeypatch.setattr(
        market_director, "get_market_data",
        lambda **kwargs: [{"timestamp": now.isoformat()}],
    )
    monkeypatch.setattr(
        market_director, "market_data_freshness",
        lambda timestamp, timeframe: {"status": "fresh"},
    )
    monkeypatch.setattr(
        market_director, "get_market_recovery_evidence",
        lambda profile_id, symbol: {"items": [{"evidence": {
            "checked_at": now.isoformat(), "resume_ready": True,
            "new_positions_allowed": True, "market_state": "OPEN",
            "broker": "HEADWAY", "account_id": "account-1",
            "account_trade_mode": "DEMO", "server": "Headway-Demo",
            "bridge_last_seen_at": "2026-12-14T12:00:00+00:00",
        }}]},
    )
    bridge = {
        "profile_id": "profile-a",
        "last_seen_at": "2026-12-14T12:00:00+00:00",
        "connected": True, "authenticated": True,
        "broker": "HEADWAY", "account_id": "account-1",
        "account_trade_mode": "DEMO", "server": "Headway-Demo",
        "account_snapshot_usable": True, "positions_truncated": False,
        "instruments": [{"symbol": "EURUSD", "quote_fresh": True, "quote_usable": True, "trade_mode": 4}],
    }
    result = market_director.assess_market_entry_readiness("EURUSD", bridge, now=now)
    assert result["ready"] is True
    assert result["policy"]["resume_blockers"] == []
    assert result["order_submission_enabled"] is False


def test_market_director_entry_readiness_blocks_without_complete_positions(monkeypatch):
    from app.services import market_director

    now = _utc("2026-12-14T12:00:00Z")
    monkeypatch.setattr(
        market_director, "get_market_session_from_bridge",
        lambda symbol, bridge, now=None: {
            "symbol": symbol, "state": "OPEN", "reason": "BROKER_SYMBOL_SESSION_OPEN",
            "existing_positions_policy": "NORMAL_RISK_MANAGEMENT",
        },
    )
    monkeypatch.setattr(
        market_director, "get_market_data",
        lambda **kwargs: [{"timestamp": now.isoformat()}],
    )
    monkeypatch.setattr(
        market_director, "market_data_freshness",
        lambda timestamp, timeframe: {"status": "fresh"},
    )
    monkeypatch.setattr(
        market_director, "get_market_recovery_evidence",
        lambda profile_id, symbol: {"items": [{"evidence": {
            "checked_at": now.isoformat(), "resume_ready": True,
            "new_positions_allowed": True, "market_state": "OPEN",
            "broker": "HEADWAY", "account_id": "account-1",
            "account_trade_mode": "DEMO", "server": "Headway-Demo",
            "bridge_last_seen_at": "2026-12-14T12:00:00+00:00",
        }}]},
    )
    bridge = {
        "profile_id": "profile-a",
        "last_seen_at": "2026-12-14T12:00:00+00:00",
        "connected": True, "authenticated": True,
        "broker": "HEADWAY", "account_id": "account-1",
        "account_trade_mode": "DEMO",
        "account_snapshot_usable": True, "positions_truncated": True,
        "instruments": [{"symbol": "EURUSD", "quote_fresh": True, "quote_usable": True, "trade_mode": 4}],
    }
    result = market_director.assess_market_entry_readiness("EURUSD", bridge, now=now)
    assert result["ready"] is False
    assert "POSITION_RECONCILIATION_REQUIRED" in result["policy"]["resume_blockers"]


def test_market_director_requires_recent_profile_recovery_evidence(monkeypatch):
    from app.services import market_director

    now = _utc("2026-12-14T12:00:00Z")
    monkeypatch.setattr(
        market_director, "get_market_session_from_bridge",
        lambda symbol, bridge, now=None: {
            "symbol": symbol, "state": "OPEN", "reason": "BROKER_SYMBOL_SESSION_OPEN",
            "existing_positions_policy": "NORMAL_RISK_MANAGEMENT",
        },
    )
    monkeypatch.setattr(
        market_director, "get_market_data",
        lambda **kwargs: [{"timestamp": now.isoformat()}],
    )
    monkeypatch.setattr(
        market_director, "market_data_freshness",
        lambda timestamp, timeframe: {"status": "fresh"},
    )
    monkeypatch.setattr(
        market_director, "get_market_recovery_evidence",
        lambda profile_id, symbol: {"items": []},
    )
    bridge = {
        "profile_id": "profile-a",
        "last_seen_at": "2026-12-14T12:00:00+00:00",
        "connected": True, "authenticated": True,
        "broker": "HEADWAY", "account_id": "account-1",
        "account_trade_mode": "DEMO",
        "account_snapshot_usable": True, "positions_truncated": False,
        "instruments": [{"symbol": "EURUSD", "quote_fresh": True, "quote_usable": True, "trade_mode": 4}],
    }
    result = market_director.assess_market_entry_readiness("EURUSD", bridge, now=now)
    assert result["ready"] is False
    assert "FRESH_MARKET_RECOVERY_EVIDENCE_REQUIRED" in result["policy"]["resume_blockers"]


def test_current_mt5_bridge_with_empty_session_array_is_unknown_not_estimated_open():
    now = _utc("2026-12-14T12:00:00Z")
    from app.services.market_sessions import get_market_session_from_bridge

    session = get_market_session_from_bridge(
        "EURUSD",
        {
            "connected": True,
            "authenticated": True,
            "market_session_telemetry_present": True,
            "market_sessions": [],
            "instruments": [{
                "symbol": "EURUSD", "trade_session_known": False,
                "trade_session_open": None,
            }],
        },
        now=now,
    )
    assert session["state"] == "UNKNOWN"
    assert session["reason"] == "MT5_SESSION_TELEMETRY_MISSING"
    assert session["new_positions_allowed"] is False


def test_market_director_blocks_close_only_symbol_mode(monkeypatch):
    from app.services import market_director

    now = _utc("2026-12-14T12:00:00Z")
    monkeypatch.setattr(
        market_director, "get_market_session_from_bridge",
        lambda symbol, bridge, now=None: {
            "symbol": symbol, "state": "OPEN", "reason": "BROKER_SYMBOL_SESSION_OPEN",
            "existing_positions_policy": "NORMAL_RISK_MANAGEMENT",
        },
    )
    monkeypatch.setattr(
        market_director, "get_market_data",
        lambda **kwargs: [{"timestamp": now.isoformat()}],
    )
    monkeypatch.setattr(
        market_director, "market_data_freshness",
        lambda timestamp, timeframe: {"status": "fresh"},
    )
    monkeypatch.setattr(
        market_director, "get_market_recovery_evidence",
        lambda profile_id, symbol: {"items": [{"evidence": {
            "checked_at": now.isoformat(), "resume_ready": True,
            "new_positions_allowed": True, "market_state": "OPEN",
            "broker": "HEADWAY", "account_id": "account-1",
            "account_trade_mode": "DEMO", "server": "Headway-Demo",
            "bridge_last_seen_at": "2026-12-14T12:00:00+00:00",
        }}]},
    )
    bridge = {
        "profile_id": "profile-a",
        "last_seen_at": "2026-12-14T12:00:00+00:00",
        "connected": True, "authenticated": True,
        "broker": "HEADWAY", "account_id": "account-1",
        "account_trade_mode": "DEMO",
        "account_snapshot_usable": True, "positions_truncated": False,
        "instruments": [{
            "symbol": "EURUSD", "quote_fresh": True,
            "quote_usable": True, "trade_mode": 3,
        }],
    }
    result = market_director.assess_market_entry_readiness("EURUSD", bridge, now=now)
    assert result["ready"] is False
    assert "BROKER_SYMBOL_NOT_ACCEPTING_NEW_ENTRIES" in result["policy"]["resume_blockers"]


def test_market_director_does_not_require_ticks_or_candles_during_daily_break(monkeypatch):
    from app.services import market_director

    now = _utc("2026-12-14T12:00:00Z")
    monkeypatch.setattr(market_director, "get_market_data", lambda **kwargs: [])
    monkeypatch.setattr(
        market_director, "get_market_recovery_evidence",
        lambda profile_id, symbol: {"items": []},
    )
    bridge = {
        "profile_id": "profile-a",
        "last_seen_at": "2026-12-14T12:00:00+00:00",
        "connected": True, "authenticated": True,
        "broker": "HEADWAY", "account_id": "account-1",
        "account_trade_mode": "DEMO",
        "account_snapshot_usable": True, "positions_truncated": False,
        "instruments": [{
            "symbol": "EURUSD", "quote_fresh": False,
            "quote_usable": False, "trade_mode": 4,
        }],
        "market_session_telemetry_present": True,
        "market_sessions": [{
            "symbol": "EURUSD", "broker_symbol": "EURUSD",
            "schedule_known": True, "session_open": False,
            "server_time_msc": int(now.timestamp() * 1000),
            "symbol_trade_mode": 4,
        }],
    }
    result = market_director.assess_market_entry_readiness("EURUSD", bridge, now=now)
    assert result["market_session"]["state"] == "DAILY_BREAK"
    assert result["ready"] is False
    assert "FRESH_BROKER_QUOTES_REQUIRED" not in result["policy"]["resume_blockers"]
    assert "FRESH_CLOSED_CANDLES_REQUIRED" not in result["policy"]["resume_blockers"]


def test_legacy_bridge_without_quote_tied_session_evidence_fails_closed():
    now = _utc("2026-12-14T12:00:00Z")
    from app.services.market_sessions import get_market_session_from_bridge

    session = get_market_session_from_bridge(
        "EURUSD",
        {
            "connected": True,
            "authenticated": True,
            "instruments": [],
            "market_sessions": [],
            "market_session_telemetry_present": False,
        },
        now=now,
    )
    assert session["state"] == "UNKNOWN"
    assert session["reason"] == "MT5_BROKER_SESSION_EVIDENCE_UNAVAILABLE"
    assert session["new_positions_allowed"] is False


def test_market_director_rejects_direction_blocked_by_long_only_symbol(monkeypatch):
    from app.services import market_director

    now = _utc("2026-12-14T12:00:00Z")
    monkeypatch.setattr(
        market_director, "get_market_session_from_bridge",
        lambda symbol, bridge, now=None: {
            "symbol": symbol, "state": "OPEN", "reason": "BROKER_SYMBOL_SESSION_OPEN",
            "existing_positions_policy": "NORMAL_RISK_MANAGEMENT",
        },
    )
    monkeypatch.setattr(market_director, "get_market_data", lambda **kwargs: [{"timestamp": now.isoformat()}])
    monkeypatch.setattr(market_director, "market_data_freshness", lambda *args, **kwargs: {"status": "fresh"})
    monkeypatch.setattr(
        market_director, "get_market_recovery_evidence",
        lambda profile_id, symbol: {"items": [{"evidence": {
            "checked_at": now.isoformat(), "resume_ready": True,
            "new_positions_allowed": True, "market_state": "OPEN",
            "broker": "HEADWAY", "account_id": "account-1",
            "account_trade_mode": "DEMO", "server": "Headway-Demo",
            "bridge_last_seen_at": "2026-12-14T12:00:00+00:00",
        }}]},
    )
    bridge = {
        "profile_id": "profile-a", "connected": True, "authenticated": True,
        "broker": "HEADWAY", "account_id": "account-1",
        "account_trade_mode": "DEMO",
        "account_snapshot_usable": True, "positions_truncated": False,
        "instruments": [{
            "symbol": "EURUSD", "quote_fresh": True, "quote_usable": True,
            "trade_mode": 1,
        }],
    }
    result = market_director.assess_market_entry_readiness(
        "EURUSD", bridge, direction="SELL", now=now,
    )
    assert result["ready"] is False
    assert result["symbol_entry_allowed"] is False
    assert "BROKER_SYMBOL_NOT_ACCEPTING_NEW_ENTRIES" in result["policy"]["resume_blockers"]


def test_market_director_keeps_real_account_entry_path_disabled(monkeypatch):
    from app.services import market_director

    now = _utc("2026-12-14T12:00:00Z")
    monkeypatch.setattr(
        market_director, "get_market_session_from_bridge",
        lambda symbol, bridge, now=None: {
            "symbol": symbol, "state": "OPEN", "reason": "BROKER_SYMBOL_SESSION_OPEN",
            "existing_positions_policy": "NORMAL_RISK_MANAGEMENT",
        },
    )
    monkeypatch.setattr(market_director, "get_market_data", lambda **kwargs: [{"timestamp": now.isoformat()}])
    monkeypatch.setattr(market_director, "market_data_freshness", lambda *args, **kwargs: {"status": "fresh"})
    monkeypatch.setattr(
        market_director, "get_market_recovery_evidence",
        lambda profile_id, symbol: {"items": [{"evidence": {
            "checked_at": now.isoformat(), "resume_ready": True,
            "new_positions_allowed": True, "market_state": "OPEN",
            "broker": "HEADWAY", "account_id": "account-1",
            "account_trade_mode": "REAL", "server": "Headway-Live",
            "bridge_last_seen_at": "2026-12-14T12:00:00+00:00",
        }}]},
    )
    bridge = {
        "profile_id": "profile-a", "last_seen_at": "2026-12-14T12:00:00+00:00",
        "connected": True, "authenticated": True,
        "broker": "HEADWAY", "account_id": "account-1",
        "account_trade_mode": "REAL", "server": "Headway-Live",
        "account_snapshot_usable": True, "positions_truncated": False,
        "instruments": [{
            "symbol": "EURUSD", "quote_fresh": True,
            "quote_usable": True, "trade_mode": 4,
        }],
    }
    result = market_director.assess_market_entry_readiness("EURUSD", bridge, now=now)
    assert result["ready"] is False
    assert result["demo_account_ready"] is False
    assert "DEMO_ACCOUNT_REQUIRED_FOR_BROKER_ENTRY" in result["policy"]["resume_blockers"]


@pytest.mark.parametrize(
    ("state", "expected_status", "expected_feed", "updates_expected", "closed_flag"),
    [
        ("DAILY_BREAK", "MARKET_CLOSED", "UPDATES_NOT_EXPECTED", False, True),
        ("WEEKEND_CLOSED", "MARKET_CLOSED", "UPDATES_NOT_EXPECTED", False, True),
        ("PRE_CLOSE", "MARKET_PRE_CLOSE", "MONITORING", True, False),
        ("REOPENING", "MARKET_REOPENING", "RECOVERY_PENDING", True, False),
        ("DISCONNECTED", "MT5_DISCONNECTED", "CONNECTION_FAILURE", False, False),
        ("UNKNOWN", "MARKET_STATE_UNKNOWN", "UNVERIFIED", False, False),
    ],
)
def test_market_policy_distinguishes_closure_from_feed_failure(
    state, expected_status, expected_feed, updates_expected, closed_flag,
):
    policy = build_market_session_policy(
        {
            "state": state,
            "existing_positions_policy": "PRESERVE_AND_RECONCILE",
        },
        quotes_fresh=False,
        candles_fresh=False,
        positions_reconciled=False,
    )

    assert policy["market_status"] == expected_status
    assert policy["feed_health"] == expected_feed
    assert policy["market_updates_expected"] is updates_expected
    assert policy["treat_stale_quotes_as_market_closed"] is closed_flag
    assert policy["allow_new_positions"] is False
    assert policy["order_submission_enabled"] is False
    if state == "DISCONNECTED":
        assert "MT5_CONNECTION_REQUIRED" in policy["resume_blockers"]
    if state == "UNKNOWN":
        assert "MT5_SESSION_STATE_UNVERIFIED" in policy["resume_blockers"]

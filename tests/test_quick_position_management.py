from __future__ import annotations

import pytest

from app.db import database
from app.services import quick_position_management, quick_trading


@pytest.fixture
def position_state_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "quick-position-state.db")
    monkeypatch.setattr(
        quick_trading, "_now",
        lambda: quick_trading.datetime.fromisoformat("2026-12-29T14:30:00+00:00"),
    )
    quick_trading.initialise_quick_session_schema()
    quick_position_management.initialise_quick_ownership_schema()
    position = {
        "position_id": "9001", "ticket": "1001", "symbol": "XAUUSD",
        "direction": "BUY", "volume": 0.01, "profit": 0.0, "swap": 0.0,
        "price_open": 1990.0, "price_current": 2000.0, "stop_loss": 1900.0, "comment": "KQTEST:entry",
        "opened_at_msc": 1798552800000,
    }
    monkeypatch.setattr(
        quick_position_management,
        "get_quick_session_ownership",
        lambda session_id: {
            "session_id": session_id, "profile_id": "default",
            "broker": "HEADWAY", "broker_account_id": "123456",
            "server_name": "Headway-Demo", "magic_number": 12345,
            "comment_tag": "KQTEST",
        },
    )
    monkeypatch.setattr(
        quick_position_management,
        "get_bridge_status",
        lambda profile_id: {
            "connected": True, "authenticated": True,
            "account_snapshot_usable": True, "positions_snapshot_present": True, "positions_truncated": False,
            "account_trade_mode": "DEMO", "heartbeat_age_seconds": 1.0,
            "instruments": [{"symbol": "XAUUSD", "quote_usable": True}],
        },
    )
    monkeypatch.setattr(
        quick_position_management,
        "identify_session_positions",
        lambda session_id, bridge: {"owned_positions": [position]},
    )
    monkeypatch.setattr(
        quick_position_management,
        "get_bridge_deal_history",
        lambda *args, **kwargs: {
            "connected": True, "deal_history_truncated": False,
            "deal_count": 4,
            "deals": [
                {
                    "ticket": "500", "position_id": "9001", "symbol": "XAUUSD",
                    "profit": 0.0, "commission": 0.0, "swap": 0.0, "fee": 0.0,
                    "volume": 0.01, "entry": "IN", "magic": 12345,
                    "comment": "KQTEST:entry", "time_msc": 1798552801000,
                },
                *[
                    {
                        "ticket": str(500 + index), "position_id": str(9001 + index),
                        "symbol": "XAUUSD", "direction": "SELL", "profit": 0.0, "commission": 0.0,
                        "swap": 0.0, "fee": 0.0, "volume": 0.01,
                        "entry": "OUT", "magic": 12345,
                        "comment": f"KQTEST:calibration-{index}",
                        "time_msc": 1798552801000 + index,
                    }
                    for index in (1, 2, 3)
                ],
            ],
        },
    )
    return position


def _record(session, position_state_db, *, current, ticket="1001", position_id="9001", **kwargs):
    position_state_db["profit"] = current
    return quick_position_management.record_quick_position_observation(
        session["id"],
        position_identifier=position_id,
        position_ticket=ticket,
        symbol="XAUUSD",
        direction="BUY",
        volume=0.01,
        now="2026-12-29T14:30:00+00:00",
        **kwargs,
    )


def _position_session():
    return quick_trading.start_quick_session(
        "broker:default:123456", 500000, execution_mode="BROKER_EXECUTION",
        equity_reference=20,
        now=quick_trading.datetime.fromisoformat("2026-12-29T14:00:00+00:00"),
    )


def _history_fixture(*, truncated=False):
    return {
        "connected": True,
        "deal_history_truncated": truncated,
        "deal_count": 2,
        "deals": [
            {
                "ticket": "501", "position_id": "9001", "symbol": "XAUUSD", "direction": "BUY",
                "profit": 0.0, "commission": -0.5, "swap": 0.0, "fee": -0.1,
                "volume": 0.01, "entry": "IN",
                "magic": 12345, "comment": "KQTEST:entry", "time_msc": 1798552801000,
            },
            {
                "ticket": "502", "position_id": "9001", "symbol": "XAUUSD", "direction": "SELL",
                "profit": 3.0, "commission": -0.25, "swap": -0.05, "fee": -0.1,
                "volume": 0.005, "entry": "OUT",
                "magic": 12345, "comment": "KQTEST:partial-close", "time_msc": 1798552810000,
            },
        ],
    }


def test_position_net_profit_attributes_floating_and_realised_pnl_and_booked_costs(
    position_state_db, monkeypatch,
):
    session = _position_session()
    position_state_db["profit"] = 12.0
    position_state_db["swap"] = -1.0
    monkeypatch.setattr(
        quick_position_management, "get_bridge_deal_history",
        lambda *args, **kwargs: _history_fixture(),
    )
    result = quick_position_management.get_verified_quick_position_net_profit(
        session["id"], "9001", estimated_exit_costs=0.2,
    )
    assert result["floating_profit"] == 12
    assert result["floating_swap"] == -1
    assert result["realised_deal_profit"] == 3
    assert result["commission"] == -0.75
    assert result["fees"] == -0.2
    assert result["deal_swap"] == -0.05
    assert result["booked_net_profit"] == 13
    assert result["current_net_profit"] == 12.8
    assert result["net_profit_verified"] is True


def test_position_net_profit_requires_explicit_positions_snapshot(position_state_db, monkeypatch):
    session = _position_session()
    original = quick_position_management.get_bridge_status
    monkeypatch.setattr(
        quick_position_management, "get_bridge_status",
        lambda profile_id: {
            **original(profile_id), "positions_snapshot_present": False,
        },
    )
    with pytest.raises(ValueError, match="complete MT5 broker position snapshot"):
        quick_position_management.get_verified_quick_position_net_profit(
            session["id"], "9001", estimated_exit_costs=0.2,
        )


def test_position_net_profit_is_not_verified_without_exit_cost_estimate(
    position_state_db, monkeypatch,
):
    session = _position_session()
    position_state_db["profit"] = 12.0
    position_state_db["swap"] = -1.0
    monkeypatch.setattr(
        quick_position_management, "get_bridge_deal_history",
        lambda *args, **kwargs: _history_fixture(),
    )
    result = quick_position_management.get_verified_quick_position_net_profit(
        session["id"], "9001",
    )
    assert result["booked_net_profit"] == 13
    assert result["current_net_profit"] is None
    assert result["net_profit_verified"] is False


def test_position_net_profit_fails_closed_on_truncated_deal_history(
    position_state_db, monkeypatch,
):
    session = _position_session()
    monkeypatch.setattr(
        quick_position_management, "get_bridge_deal_history",
        lambda *args, **kwargs: _history_fixture(truncated=True),
    )
    with pytest.raises(ValueError, match="Complete authenticated MT5 deal history"):
        quick_position_management.get_verified_quick_position_net_profit(
            session["id"], "9001", estimated_exit_costs=0.2,
        )



def test_exit_cost_estimate_uses_median_of_three_or_more_owned_close_deals(
    position_state_db, monkeypatch,
):
    session = _position_session()
    position_state_db["profit"] = 12.0
    position_state_db["swap"] = -1.0
    history = _history_fixture()
    history["deals"].extend([
        {
            "ticket": "503", "position_id": "9002", "symbol": "XAUUSD", "direction": "SELL",
            "profit": 1.0, "commission": -0.2, "swap": 0.0, "fee": -0.1,
            "volume": 0.02, "entry": "OUT",
            "magic": 12345, "comment": "KQTEST:close-2", "time_msc": 1798552820000,
        },
        {
            "ticket": "504", "position_id": "9003", "symbol": "XAUUSD", "direction": "SELL",
            "profit": 2.0, "commission": -0.1, "swap": 0.0, "fee": -0.05,
            "volume": 0.01, "entry": "OUT",
            "magic": 12345, "comment": "KQTEST:close-3", "time_msc": 1798552830000,
        },
    ])
    history["deal_count"] = len(history["deals"])
    monkeypatch.setattr(
        quick_position_management, "get_bridge_deal_history",
        lambda *args, **kwargs: history,
    )
    result = quick_position_management.get_verified_quick_position_net_profit(
        session["id"], "9001",
    )
    assert result["exit_cost_estimate_source"] == "MEDIAN_OF_THREE_OR_MORE_SESSION_EXIT_DEALS"
    assert result["exit_cost_estimate_sample_count"] == 3
    assert result["estimated_exit_costs"] == 0.15
    assert result["current_net_profit"] == 12.85
    assert result["net_profit_verified"] is True



def test_position_peak_is_persisted_by_session_and_stable_position_identifier(position_state_db):
    session = _position_session()
    first = _record(session, position_state_db, current=8)
    second = _record(session, position_state_db, current=5)
    assert first["peak_net_profit"] == 8
    assert second["peak_net_profit"] == 8
    assert second["position_ticket"] == "1001"
    assert second["position_identifier"] == "9001"
    assert len(quick_position_management.list_quick_position_management_state(session["id"])) == 1


def test_position_state_uses_immutable_session_trailing_preference(position_state_db):
    session = quick_trading.start_quick_session(
        "broker:default:123456", 500000, execution_mode="BROKER_EXECUTION",
        equity_reference=20, profit_trailing_enabled=True,
        now=quick_trading.datetime.fromisoformat("2026-12-29T14:00:00+00:00"),
    )
    _record(session, position_state_db, current=10)
    result = _record(session, position_state_db, current=3)
    assert result["trailing_enabled"] == 1
    assert result["decision"]["reason"] == "PROFIT_TRAIL"
    assert result["broker_command_queued"] is False


def test_disabled_session_trail_does_not_close_on_peak_retracement(position_state_db):
    session = _position_session()
    _record(session, position_state_db, current=10)
    result = _record(session, position_state_db, current=2)
    assert result["trailing_enabled"] == 0
    assert result["decision"]["decision"] == "HOLD"
    assert result["decision"]["reason"] is None


def test_position_observation_requires_a_verified_exit_cost_estimate(position_state_db, monkeypatch):
    session = _position_session()
    monkeypatch.setattr(
        quick_position_management, "get_bridge_deal_history",
        lambda *args, **kwargs: {
            "connected": True, "deal_history_truncated": False, "deal_count": 1,
            "deals": [{
                "ticket": "500", "position_id": "9001", "symbol": "XAUUSD", "direction": "BUY",
                "profit": 0.0, "commission": 0.0, "swap": 0.0, "fee": 0.0,
                "volume": 0.01, "entry": "IN", "magic": 12345,
                "comment": "KQTEST:entry", "time_msc": 1798552801000,
            }],
        },
    )
    with pytest.raises(ValueError, match="remaining-exit-cost estimate"):
        quick_position_management.record_quick_position_observation(
            session["id"], position_identifier="9001", position_ticket="1001",
            symbol="XAUUSD", direction="BUY", volume=0.01,
            now="2026-12-29T14:30:00+00:00",
        )


def test_position_peak_cannot_be_reused_across_sessions(position_state_db):
    first_session = _position_session()
    first = _record(first_session, position_state_db, current=12)
    quick_trading.evaluate_quick_session(first_session["id"], realised_pnl=500000, floating_pnl=0)
    quick_trading.complete_quick_session(first_session["id"], all_session_positions_closed=True)
    second_session = quick_trading.start_quick_session(
        "broker:default:123456", 500000, execution_mode="BROKER_EXECUTION",
        equity_reference=20,
        now=quick_trading.datetime.fromisoformat("2026-12-29T14:00:00+00:00"),
    )
    second = _record(second_session, position_state_db, current=1)
    assert first["peak_net_profit"] == 12
    assert second["peak_net_profit"] == 1
    assert first["session_id"] != second["session_id"]



def test_active_quick_session_manager_queues_one_close_through_existing_command_path(
    position_state_db, monkeypatch,
):
    from app.live import execution_commands

    session = _position_session()
    position_state_db["profit"] = 20.0
    history = _history_fixture()
    history["deals"].extend([
        {
            "ticket": "503", "position_id": "9002", "symbol": "XAUUSD", "direction": "SELL",
            "profit": 1.0, "commission": -0.2, "swap": 0.0, "fee": -0.1,
            "volume": 0.02, "entry": "OUT",
            "magic": 12345, "comment": "KQTEST:close-2", "time_msc": 1798552820000,
        },
        {
            "ticket": "504", "position_id": "9003", "symbol": "XAUUSD", "direction": "SELL",
            "profit": 2.0, "commission": -0.1, "swap": 0.0, "fee": -0.05,
            "volume": 0.01, "entry": "OUT",
            "magic": 12345, "comment": "KQTEST:close-3", "time_msc": 1798552830000,
        },
    ])
    history["deal_count"] = len(history["deals"])
    monkeypatch.setattr(
        quick_position_management, "get_bridge_deal_history",
        lambda *args, **kwargs: history,
    )
    queued = []
    monkeypatch.setattr(execution_commands, "BROKER_COMMANDS_ENABLED", True)
    monkeypatch.setattr(
        execution_commands, "queue_demo_position_management",
        lambda *args, **kwargs: queued.append(kwargs) or {
            "command_id": "close-1", "state": "QUEUED", "already_queued": False,
        },
    )
    result = quick_position_management.process_quick_session_position_exits(
        session["id"],
        opportunity={
            "status": "published", "direction": "BUY",
            "strategy_action": {
                "action": "BUY",
                "evidence": {
                    "m1_trend": "UP", "m5_trend": "UP", "m15_trend": "UP",
                    "current_m1_direction": "UP", "m1_structure_triggered": True,
                    "seconds_to_m1_close": 20,
                },
            },
        },
    )
    assert result["status"] == "evaluated"
    assert len(result["decisions"]) == 1
    assert result["decisions"][0]["selected_tier"] == "C"
    assert result["decisions"][0]["decision"] == "CLOSE"
    assert result["decisions"][0]["reason"] == "POSITION_TIER"
    assert len(queued) == 1
    assert queued[0]["position_identifier"] == "9001"
    assert queued[0]["action"] == "CLOSE"


def test_active_quick_session_manager_requires_explicit_positions_snapshot(
    position_state_db, monkeypatch,
):
    session = _position_session()
    original = quick_position_management.get_bridge_status
    monkeypatch.setattr(
        quick_position_management, "get_bridge_status",
        lambda profile_id: {
            **original(profile_id), "positions_snapshot_present": False,
        },
    )
    with pytest.raises(
        ValueError, match="fresh authenticated complete MT5 broker snapshot"
    ):
        quick_position_management.process_quick_session_position_exits(
            session["id"], opportunity=None,
        )


def test_active_quick_session_manager_blocks_exit_without_cost_estimate_samples(
    position_state_db, monkeypatch,
):
    from app.live import execution_commands

    session = _position_session()
    position_state_db["profit"] = 20.0
    monkeypatch.setattr(
        quick_position_management, "get_bridge_deal_history",
        lambda *args, **kwargs: {
            "connected": True, "deal_history_truncated": False, "deal_count": 1,
            "deals": [{
                "ticket": "500", "position_id": "9001", "symbol": "XAUUSD", "direction": "BUY",
                "profit": 0.0, "commission": 0.0, "swap": 0.0, "fee": 0.0,
                "volume": 0.01, "entry": "IN", "magic": 12345,
                "comment": "KQTEST:entry", "time_msc": 1798552801000,
            }],
        },
    )
    queued = []
    monkeypatch.setattr(execution_commands, "BROKER_COMMANDS_ENABLED", True)
    monkeypatch.setattr(
        execution_commands, "queue_demo_position_management",
        lambda *args, **kwargs: queued.append(kwargs),
    )
    result = quick_position_management.process_quick_session_position_exits(
        session["id"], opportunity=None,
    )
    assert result["status"] == "blocked"
    assert len(result["blocked_positions"]) == 1
    assert "exit-cost estimate" in result["blocked_positions"][0]["reason"]
    assert queued == []



def test_exit_costs_can_use_complete_audited_broker_history_outside_quick_ownership(
    position_state_db, monkeypatch,
):
    session = _position_session()
    position_state_db["profit"] = 10.0
    history = {
        "connected": True, "deal_history_truncated": False,
        "deal_history_audit_truncated": False,
        "deal_history_audit_lookback_hours": 2160,
        "deal_count": 4,
        "deals": [
            {
                "ticket": "601", "position_id": "9001", "symbol": "XAUUSD", "direction": "BUY",
                "profit": 0.0, "commission": -0.2, "swap": 0.0, "fee": 0.0,
                "volume": 0.01, "entry": "IN", "magic": 12345,
                "comment": "KQTEST:entry", "time_msc": 1798552801000,
            },
            *[
                {
                    "ticket": str(710 + index), "position_id": str(8100 + index),
                    "symbol": "XAUUSD", "direction": "SELL", "profit": 1.0,
                    "commission": -0.1, "swap": 0.0, "fee": 0.0,
                    "volume": 0.01, "entry": "OUT", "magic": 98765,
                    "comment": "manual-trade",
                    "time_msc": 1798000000000 + index,
                }
                for index in (1, 2, 3)
            ],
        ],
    }
    monkeypatch.setattr(
        quick_position_management, "get_bridge_deal_history",
        lambda *args, **kwargs: history,
    )
    result = quick_position_management.get_verified_quick_position_net_profit(
        session["id"], "9001",
    )
    assert result["exit_cost_estimate_source"] == "MEDIAN_OF_THREE_OR_MORE_AUDITED_BROKER_EXIT_DEALS"
    assert result["exit_cost_estimate_sample_count"] == 3
    assert result["estimated_exit_costs"] == 0.1
    assert result["current_net_profit"] == 9.7
    assert result["net_profit_verified"] is True


def test_exit_costs_can_use_complete_audited_history_from_prior_quick_sessions(
    position_state_db, monkeypatch,
):
    session = _position_session()
    position_state_db["profit"] = 10.0
    with database.get_connection() as db:
        db.execute("""
            INSERT INTO quick_session_execution_ownership (
                session_id, profile_id, broker, broker_account_id, server_name,
                magic_number, comment_tag, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            "prior-quick-session", "default", "HEADWAY", "123456",
            "Headway-Demo", 67890, "KQOLD", "2026-12-20T10:00:00+00:00",
        ))
    history = {
        "connected": True, "deal_history_truncated": False,
        "deal_history_audit_truncated": False,
        "deal_history_audit_lookback_hours": 2160,
        "deal_count": 4,
        "deals": [
            {
                "ticket": "601", "position_id": "9001", "symbol": "XAUUSD", "direction": "BUY",
                "profit": 0.0, "commission": -0.2, "swap": 0.0, "fee": 0.0,
                "volume": 0.01, "entry": "IN", "magic": 12345,
                "comment": "KQTEST:entry", "time_msc": 1798552801000,
            },
            {
                "ticket": "701", "position_id": "8001", "symbol": "XAUUSD", "direction": "SELL",
                "profit": 0.0, "commission": -0.1, "swap": 0.0, "fee": 0.0,
                "volume": 0.01, "entry": "OUT", "magic": 67890,
                "comment": "KQOLD:exit-1", "time_msc": 1798000000000,
            },
            {
                "ticket": "702", "position_id": "8002", "symbol": "XAUUSD", "direction": "SELL",
                "profit": 0.0, "commission": -0.2, "swap": 0.0, "fee": 0.0,
                "volume": 0.02, "entry": "OUT", "magic": 67890,
                "comment": "KQOLD:exit-2", "time_msc": 1798000001000,
            },
            {
                "ticket": "703", "position_id": "8003", "symbol": "XAUUSD", "direction": "SELL",
                "profit": 0.0, "commission": -0.3, "swap": 0.0, "fee": 0.0,
                "volume": 0.03, "entry": "OUT", "magic": 67890,
                "comment": "KQOLD:exit-3", "time_msc": 1798000002000,
            },
        ],
    }
    monkeypatch.setattr(
        quick_position_management, "get_bridge_deal_history",
        lambda *args, **kwargs: history,
    )
    result = quick_position_management.get_verified_quick_position_net_profit(
        session["id"], "9001",
    )
    assert result["exit_cost_estimate_source"] == "MEDIAN_OF_THREE_OR_MORE_AUDITED_BROKER_EXIT_DEALS"
    assert result["exit_cost_estimate_sample_count"] == 3
    assert result["estimated_exit_costs"] == 0.1
    assert result["current_net_profit"] == 9.7
    assert result["net_profit_verified"] is True


def test_incomplete_audit_history_cannot_supply_prior_session_exit_cost_samples(
    position_state_db, monkeypatch,
):
    session = _position_session()
    with database.get_connection() as db:
        db.execute("""
            INSERT INTO quick_session_execution_ownership (
                session_id, profile_id, broker, broker_account_id, server_name,
                magic_number, comment_tag, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            "prior-quick-session", "default", "HEADWAY", "123456",
            "Headway-Demo", 67890, "KQOLD", "2026-12-20T10:00:00+00:00",
        ))
    history = {
        "connected": True, "deal_history_truncated": False,
        "deal_history_audit_truncated": True,
        "deal_history_audit_lookback_hours": 2160,
        "deal_count": 4,
        "deals": [
            {
                "ticket": "601", "position_id": "9001", "symbol": "XAUUSD", "direction": "BUY",
                "profit": 0.0, "commission": 0.0, "swap": 0.0, "fee": 0.0,
                "volume": 0.01, "entry": "IN", "magic": 12345,
                "comment": "KQTEST:entry", "time_msc": 1798552801000,
            },
            *[
                {
                    "ticket": str(700 + index), "position_id": str(8000 + index),
                    "symbol": "XAUUSD", "direction": "SELL", "profit": 0.0, "commission": -0.1,
                    "swap": 0.0, "fee": 0.0, "volume": 0.01, "entry": "OUT",
                    "magic": 67890, "comment": f"KQOLD:exit-{index}",
                    "time_msc": 1798000000000 + index,
                }
                for index in (1, 2, 3)
            ],
        ],
    }
    monkeypatch.setattr(
        quick_position_management, "get_bridge_deal_history",
        lambda *args, **kwargs: history,
    )
    result = quick_position_management.get_verified_quick_position_net_profit(
        session["id"], "9001",
    )
    assert result["estimated_exit_costs"] is None
    assert result["current_net_profit"] is None
    assert result["net_profit_verified"] is False


def test_quick_position_net_profit_attribution_accepts_real_mt5_in_the_same_live_workspace(
    position_state_db, monkeypatch,
):
    session = _position_session()
    original = quick_position_management.get_bridge_status
    monkeypatch.setattr(
        quick_position_management, "get_bridge_status",
        lambda profile_id: {
            **original(profile_id),
            "account_trade_mode": "REAL",
            "server": "Headway-Demo",
        },
    )
    result = quick_position_management.get_verified_quick_position_net_profit(
        session["id"], "9001",
    )
    assert result["ownership_verified"] is True
    assert result["net_profit_verified"] is True
    assert result["symbol"] == "XAUUSD"



@pytest.mark.parametrize(
    ("direction", "entry_price", "stop_loss", "expected"),
    [
        ("BUY", 1990.0, 1900.0, False),
        ("BUY", 1990.0, 1990.0, False),
        ("BUY", 1990.0, 1991.0, True),
        ("SELL", 2010.0, 2100.0, False),
        ("SELL", 2010.0, 2010.0, False),
        ("SELL", 2010.0, 2009.0, True),
    ],
)
def test_d_tier_runner_requires_stop_beyond_actual_entry(
    position_state_db, monkeypatch, direction, entry_price, stop_loss, expected,
):
    from app.services import quick_position_management as manager

    session = _position_session()
    position_state_db["direction"] = direction
    position_state_db["price_open"] = entry_price
    position_state_db["price_current"] = 1980.0 if direction == "SELL" else 2020.0
    position_state_db["stop_loss"] = stop_loss
    captured = {}

    def record(*args, **kwargs):
        captured.update(kwargs["runner_evidence"] or {})
        return {
            "decision": {
                "decision": "HOLD", "reason": None, "selected_tier": "D",
                "current_net_profit": 100.0, "peak_net_profit": 100.0,
                "trailing_enabled": False,
            },
            "net_profit_attribution": {
                "exit_cost_estimate_source": "TEST", "exit_cost_estimate_sample_count": 3,
            },
        }

    monkeypatch.setattr(manager, "record_quick_position_observation", record)
    trend = "UP" if direction == "BUY" else "DOWN"
    result = manager.process_quick_session_position_exits(
        session["id"],
        opportunity={
            "direction": direction,
            "strategy_action": {
                "action": direction,
                "evidence": {
                    "m1_trend": trend, "m5_trend": trend, "m15_trend": trend,
                    "current_m1_direction": trend, "m1_structure_triggered": True,
                    "seconds_to_m1_close": 40,
                },
            },
        },
    )
    assert captured["protective_stop_confirmed"] is expected
    assert result["decisions"][0]["selected_tier"] == "D"

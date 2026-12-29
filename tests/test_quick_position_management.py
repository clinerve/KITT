from __future__ import annotations

import pytest

from app.db import database
from app.services import quick_position_management, quick_trading


@pytest.fixture
def position_state_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "quick-position-state.db")
    quick_trading.initialise_quick_session_schema()
    monkeypatch.setattr(
        quick_position_management,
        "get_quick_session_ownership",
        lambda session_id: {
            "session_id": session_id,
            "profile_id": "default",
            "broker": "HEADWAY",
            "broker_account_id": "123456",
            "server_name": "Headway-Demo",
        },
    )
    monkeypatch.setattr(
        quick_position_management,
        "get_bridge_status",
        lambda profile_id: {
            "connected": True, "authenticated": True,
            "account_snapshot_usable": True, "positions_truncated": False,
        },
    )
    monkeypatch.setattr(
        quick_position_management,
        "identify_session_positions",
        lambda session_id, bridge: {
            "owned_positions": [{
                "position_id": "9001", "ticket": "1001", "symbol": "XAUUSD",
                "direction": "BUY", "volume": 0.01,
            }],
        },
    )


def _record(session, *, current, ticket="1001", position_id="9001", **kwargs):
    return quick_position_management.record_quick_position_observation(
        session["id"],
        position_identifier=position_id,
        position_ticket=ticket,
        symbol="XAUUSD",
        direction="BUY",
        volume=0.01,
        current_net_profit=current,
        snapshot_verified=True,
        net_profit_verified=True,
        now="2026-12-29T14:30:00+00:00",
        **kwargs,
    )


def test_position_peak_is_persisted_by_session_and_stable_position_identifier(position_state_db):
    session = quick_trading.start_quick_session(
        "broker:default:123456", 1000, execution_mode="BROKER_EXECUTION",
        equity_reference=20,
    )
    first = _record(session, current=8)
    second = _record(session, current=5, ticket="2002")
    assert first["peak_net_profit"] == 8
    assert second["peak_net_profit"] == 8
    assert second["position_ticket"] == "2002"
    assert second["position_identifier"] == "9001"
    assert len(quick_position_management.list_quick_position_management_state(session["id"])) == 1


def test_position_state_uses_immutable_session_trailing_preference(position_state_db):
    session = quick_trading.start_quick_session(
        "broker:default:123456", 1000, execution_mode="BROKER_EXECUTION",
        equity_reference=20, profit_trailing_enabled=True,
    )
    _record(session, current=10)
    result = _record(session, current=3)
    assert result["trailing_enabled"] == 1
    assert result["decision"]["reason"] == "PROFIT_TRAIL"
    assert result["broker_command_queued"] is False


def test_disabled_session_trail_does_not_close_on_peak_retracement(position_state_db):
    session = quick_trading.start_quick_session(
        "broker:default:123456", 1000, execution_mode="BROKER_EXECUTION",
        equity_reference=20, profit_trailing_enabled=False,
    )
    _record(session, current=10)
    result = _record(session, current=2)
    assert result["trailing_enabled"] == 0
    assert result["decision"]["decision"] == "HOLD"
    assert result["decision"]["reason"] is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"snapshot_verified": False},
        {"net_profit_verified": False},
    ],
)
def test_position_observation_requires_verified_snapshot_and_net_profit(
    position_state_db, overrides,
):
    session = quick_trading.start_quick_session(
        "broker:default:123456", 1000, execution_mode="BROKER_EXECUTION",
        equity_reference=20,
    )
    values = dict(
        position_identifier="9001", position_ticket="1001", symbol="XAUUSD",
        direction="BUY", volume=0.01, current_net_profit=5,
        snapshot_verified=True, net_profit_verified=True,
        now="2026-12-29T14:30:00+00:00",
    )
    values.update(overrides)
    with pytest.raises(ValueError, match="verified complete broker snapshot"):
        quick_position_management.record_quick_position_observation(session["id"], **values)


def test_position_peak_cannot_be_reused_across_sessions(position_state_db):
    first_session = quick_trading.start_quick_session(
        "broker:default:123456", 1000, execution_mode="BROKER_EXECUTION",
        equity_reference=20,
    )
    first = _record(first_session, current=12)
    quick_trading.evaluate_quick_session(first_session["id"], realised_pnl=1000, floating_pnl=0)
    quick_trading.complete_quick_session(first_session["id"], all_session_positions_closed=True)
    second_session = quick_trading.start_quick_session(
        "broker:default:123456", 1000, execution_mode="BROKER_EXECUTION",
        equity_reference=20,
    )
    second = _record(second_session, current=1)
    assert first["peak_net_profit"] == 12
    assert second["peak_net_profit"] == 1
    assert first["session_id"] != second["session_id"]

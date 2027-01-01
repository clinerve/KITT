import pytest
from fastapi import HTTPException

from app.api import quick_routes


def _disable_broker_capabilities(monkeypatch):
    monkeypatch.setattr(quick_routes, "_broker_execution_capabilities", lambda session, profile_id=None: {
        "execution_enabled": False, "order_submission_enabled": False,
        "position_closure_enabled": False, "broker_commands_enabled": True,
        "broker_entry_armed": False,
    })


def test_start_quick_session_defaults_to_virtual_demo_and_is_non_broker(monkeypatch):
    monkeypatch.setattr(
        quick_routes,
        "get_account",
        lambda account_id: {"id": account_id, "enabled": 1, "currency": "USD", "equity": 100.0},
    )
    expected = {"id": "session-1", "status": "RUNNING", "execution_mode": "VIRTUAL_DEMO"}
    captured = {}
    def start(account_id, target, *, execution_mode, equity_reference, profit_trailing_enabled):
        captured["profit_trailing_enabled"] = profit_trailing_enabled
        return {**expected, "execution_mode": execution_mode}
    monkeypatch.setattr(quick_routes, "start_quick_session", start)

    result = quick_routes.create_quick_session(
        "demo-1",
        quick_routes.QuickSessionStartRequest(profit_target=250),
    )

    assert result["session"] == expected
    assert captured["profit_trailing_enabled"] is False
    assert result["execution_enabled"] is False
    assert "Virtual Demo" in result["message"]


def test_start_quick_session_requires_active_demo_account(monkeypatch):
    monkeypatch.setattr(quick_routes, "get_account", lambda account_id: None)

    with pytest.raises(HTTPException) as error:
        quick_routes.create_quick_session(
            "missing",
            quick_routes.QuickSessionStartRequest(profit_target=10),
        )

    assert error.value.status_code == 404


def test_start_quick_session_requires_usd_account(monkeypatch):
    monkeypatch.setattr(
        quick_routes,
        "get_account",
        lambda account_id: {"id": account_id, "enabled": 1, "currency": "NGN"},
    )

    with pytest.raises(HTTPException) as error:
        quick_routes.create_quick_session(
            "demo-1",
            quick_routes.QuickSessionStartRequest(profit_target=10),
        )

    assert error.value.status_code == 409


def test_start_quick_session_maps_active_session_conflict(monkeypatch):
    monkeypatch.setattr(
        quick_routes,
        "get_account",
        lambda account_id: {"id": account_id, "enabled": 1, "currency": "USD"},
    )

    def reject_duplicate(account_id, target, *, execution_mode, equity_reference, profit_trailing_enabled):
        raise ValueError("This account already has an active Quick Trading session.")

    monkeypatch.setattr(quick_routes, "start_quick_session", reject_duplicate)

    with pytest.raises(HTTPException) as error:
        quick_routes.create_quick_session(
            "demo-1",
            quick_routes.QuickSessionStartRequest(profit_target=10),
        )

    assert error.value.status_code == 409


def test_active_session_endpoint_returns_monitoring_only(monkeypatch):
    expected = {"id": "session-1", "status": "RUNNING"}
    monkeypatch.setattr(
        quick_routes,
        "get_account",
        lambda account_id: {"id": account_id, "enabled": 1, "currency": "USD"},
    )
    monkeypatch.setattr(quick_routes, "get_active_quick_session", lambda account_id: expected)

    result = quick_routes.read_active_quick_session("demo-1")

    assert result["session"] == expected
    assert result["execution_enabled"] is False


def test_session_detail_returns_not_found(monkeypatch):
    monkeypatch.setattr(quick_routes, "get_quick_session", lambda session_id: None)

    with pytest.raises(HTTPException) as error:
        quick_routes.read_quick_session("missing")

    assert error.value.status_code == 404


def test_bind_quick_session_ownership_reports_capabilities(monkeypatch):
    _disable_broker_capabilities(monkeypatch)
    monkeypatch.setattr(quick_routes, "get_quick_session", lambda session_id: {
        "id": session_id, "status": "RUNNING", "execution_mode": "BROKER_EXECUTION",
    })
    expected = {"session_id": "session-1", "magic_number": 123, "comment_tag": "KQABC"}
    monkeypatch.setattr(
        quick_routes, "bind_quick_session_ownership", lambda session_id, profile_id: expected
    )
    result = quick_routes.bind_quick_session_broker_ownership(
        "session-1",
        quick_routes.QuickSessionOwnershipRequest(profile_id="default"),
    )
    assert result["ownership"] == expected
    assert result["execution_enabled"] is False
    assert result["order_submission_enabled"] is False
    assert result["position_closure_enabled"] is False
    assert result["position_closure_enabled"] is False


def test_bind_quick_session_ownership_maps_invalid_binding_to_conflict(monkeypatch):
    def reject(session_id, profile_id):
        raise ValueError("A fresh authenticated MT5 bridge is required.")

    monkeypatch.setattr(quick_routes, "bind_quick_session_ownership", reject)
    with pytest.raises(HTTPException) as error:
        quick_routes.bind_quick_session_broker_ownership(
            "session-1",
            quick_routes.QuickSessionOwnershipRequest(profile_id="default"),
        )
    assert error.value.status_code == 409


def test_read_quick_session_ownership_reconciles_server_side(monkeypatch):
    _disable_broker_capabilities(monkeypatch)
    session = {"id": "session-1", "status": "RUNNING"}
    ownership = {"session_id": "session-1", "profile_id": "default"}
    bridge = {"connected": True, "authenticated": True}
    reconciliation = {"owned_position_count": 1, "ownership_verified": True}
    monkeypatch.setattr(quick_routes, "get_quick_session", lambda session_id: session)
    monkeypatch.setattr(quick_routes, "get_quick_session_ownership", lambda session_id: ownership)
    monkeypatch.setattr(quick_routes, "get_bridge_status", lambda profile_id: bridge)

    def identify(session_id, snapshot):
        assert session_id == "session-1"
        assert snapshot is bridge
        return reconciliation

    monkeypatch.setattr(quick_routes, "identify_session_positions", identify)
    result = quick_routes.read_quick_session_broker_ownership("session-1")
    assert result["ownership"] == ownership
    assert result["reconciliation"] == reconciliation
    assert result["execution_enabled"] is False
    assert result["order_submission_enabled"] is False
    assert result["position_closure_enabled"] is False


def test_read_quick_session_ownership_requires_existing_session(monkeypatch):
    monkeypatch.setattr(quick_routes, "get_quick_session", lambda session_id: None)
    with pytest.raises(HTTPException) as error:
        quick_routes.read_quick_session_broker_ownership("missing")
    assert error.value.status_code == 404


def test_read_quick_session_ownership_requires_binding(monkeypatch):
    monkeypatch.setattr(
        quick_routes, "get_quick_session", lambda session_id: {"id": session_id, "status": "RUNNING"}
    )
    monkeypatch.setattr(quick_routes, "get_quick_session_ownership", lambda session_id: None)
    with pytest.raises(HTTPException) as error:
        quick_routes.read_quick_session_broker_ownership("session-1")
    assert error.value.status_code == 409


def test_read_quick_session_ownership_fails_closed_on_bridge_reconciliation_error(monkeypatch):
    monkeypatch.setattr(
        quick_routes, "get_quick_session", lambda session_id: {"id": session_id, "status": "RUNNING"}
    )
    monkeypatch.setattr(
        quick_routes, "get_quick_session_ownership",
        lambda session_id: {"session_id": session_id, "profile_id": "default"},
    )
    monkeypatch.setattr(quick_routes, "get_bridge_status", lambda profile_id: {})
    monkeypatch.setattr(
        quick_routes, "identify_session_positions",
        lambda session_id, snapshot: (_ for _ in ()).throw(ValueError("Bridge is stale.")),
    )
    with pytest.raises(HTTPException) as error:
        quick_routes.read_quick_session_broker_ownership("session-1")
    assert error.value.status_code == 409


def test_reconcile_quick_session_pnl_route_uses_server_side_result(monkeypatch):
    _disable_broker_capabilities(monkeypatch)
    expected = {
        "session": {"id": "session-1", "status": "RUNNING"},
        "net_session_pnl": 12.5,
        "order_submission_enabled": False,
    }
    monkeypatch.setattr(
        quick_routes, "reconcile_quick_session_pnl", lambda session_id: expected
    )
    monkeypatch.setattr(
        quick_routes, "get_quick_session_ownership",
        lambda session_id: {"profile_id": "default"},
    )
    result = quick_routes.reconcile_quick_session_broker_pnl("session-1")
    assert result["reconciliation"] == expected
    assert result["execution_enabled"] is False
    assert result["order_submission_enabled"] is False
    assert result["position_closure_enabled"] is False


def test_reconcile_quick_session_pnl_route_maps_unsafe_snapshot_to_conflict(monkeypatch):
    def reject(session_id):
        raise ValueError("Broker deal history is incomplete.")

    monkeypatch.setattr(quick_routes, "reconcile_quick_session_pnl", reject)
    with pytest.raises(HTTPException) as error:
        quick_routes.reconcile_quick_session_broker_pnl("session-1")
    assert error.value.status_code == 409



def test_confirm_quick_session_closure_route_is_server_verified_and_monitoring_only(monkeypatch):
    _disable_broker_capabilities(monkeypatch)
    expected = {
        "session": {"id": "session-1", "status": "COMPLETED"},
        "all_session_positions_closed": True,
        "order_submission_enabled": False,
        "position_closure_enabled": False,
    }
    monkeypatch.setattr(quick_routes, "confirm_quick_session_closure", lambda session_id: expected)
    monkeypatch.setattr(
        quick_routes, "get_quick_session_ownership",
        lambda session_id: {"profile_id": "default"},
    )
    result = quick_routes.confirm_quick_session_broker_closure("session-1")
    assert result["closure"] == expected
    assert result["execution_enabled"] is False
    assert result["order_submission_enabled"] is False
    assert result["position_closure_enabled"] is False


def test_confirm_quick_session_closure_route_maps_unverified_state_to_conflict(monkeypatch):
    monkeypatch.setattr(
        quick_routes, "confirm_quick_session_closure",
        lambda session_id: (_ for _ in ()).throw(ValueError("Session still owns positions.")),
    )
    with pytest.raises(HTTPException) as error:
        quick_routes.confirm_quick_session_broker_closure("session-1")
    assert error.value.status_code == 409



def test_quick_session_sizing_preflight_route_returns_monitoring_only_result(monkeypatch):
    expected = {
        "sizing": {"sizing": {"approved": True, "volume": 0.1}},
        "order_submission_enabled": False,
        "position_closure_enabled": False,
    }
    monkeypatch.setattr(
        quick_routes, "calculate_quick_session_sizing_preflight",
        lambda session_id, **kwargs: expected,
    )
    payload = quick_routes.QuickSessionSizingPreflightRequest(
        symbol="EURUSD", direction="BUY", stop_loss=1.099,
        risk_budget_percent=1.0,
    )
    result = quick_routes.preflight_quick_session_sizing("session-1", payload)
    assert result["status"] == "preflight_passed"
    assert result["preflight"] == expected
    assert result["execution_enabled"] is False
    assert result["order_submission_enabled"] is False
    assert result["position_closure_enabled"] is False


def test_quick_session_sizing_preflight_route_reports_insufficient_risk_budget(monkeypatch):
    expected = {
        "sizing": {"sizing": {"approved": False, "volume": 0.0}},
        "order_submission_enabled": False,
    }
    monkeypatch.setattr(
        quick_routes, "calculate_quick_session_sizing_preflight",
        lambda session_id, **kwargs: expected,
    )
    payload = quick_routes.QuickSessionSizingPreflightRequest(
        symbol="XAUUSD", direction="SELL", stop_loss=3800.0,
        risk_budget_percent=0.25,
    )
    result = quick_routes.preflight_quick_session_sizing("session-1", payload)
    assert result["status"] == "preflight_rejected"
    assert result["preflight"]["sizing"]["sizing"]["approved"] is False
    assert result["order_submission_enabled"] is False


def test_quick_session_sizing_preflight_route_maps_unsafe_account_state(monkeypatch):
    monkeypatch.setattr(
        quick_routes, "calculate_quick_session_sizing_preflight",
        lambda session_id, **kwargs: (_ for _ in ()).throw(
            ValueError("Every open account position must have a valid broker-side stop loss.")
        ),
    )
    payload = quick_routes.QuickSessionSizingPreflightRequest(
        symbol="EURUSD", direction="BUY", stop_loss=1.099,
        risk_budget_percent=1.0,
    )
    with pytest.raises(HTTPException) as error:
        quick_routes.preflight_quick_session_sizing("session-1", payload)
    assert error.value.status_code == 409
    assert "stop loss" in str(error.value.detail).lower()



def test_start_quick_session_keeps_broker_quick_monitoring_only_during_validation(monkeypatch):
    monkeypatch.setattr(quick_routes, "get_profile_broker", lambda profile_id: {
        "broker":"HEADWAY","account_id":"demo-1","server_name":"Headway-Demo",
    })
    monkeypatch.setattr(quick_routes, "get_bridge_status", lambda profile_id: {
        "connected":True,"authenticated":True,"trading_allowed":True,
        "account_snapshot_usable":True,
        "account_currency":"USD","equity":15000.0,"account_trade_mode":"DEMO",
        "broker_entry_armed":True,
        "positions_snapshot_present":True,"positions_truncated":False,
        "heartbeat_age_seconds":1.0,
        "broker":"HEADWAY","account_id":"demo-1","server":"Headway-Demo",
    })
    monkeypatch.setattr(quick_routes, "bind_quick_session_ownership", lambda session_id, profile_id: {
        "session_id":session_id,"profile_id":profile_id,
    })
    captured = {}

    def start(account_id, target, *, execution_mode, equity_reference, profit_trailing_enabled):
        captured["execution_mode"] = execution_mode
        captured["equity_reference"] = equity_reference
        captured["profit_trailing_enabled"] = profit_trailing_enabled
        return {"id": "session-broker", "status": "RUNNING", "execution_mode": execution_mode}

    monkeypatch.setattr(quick_routes, "start_quick_session", start)
    result = quick_routes.create_quick_session(
        "demo-1",
        quick_routes.QuickSessionStartRequest(
            profit_target=250, execution_mode="BROKER_EXECUTION", profile_id="profile-a",
            profit_trailing_enabled=True,
        ),
    )
    assert captured["execution_mode"] == "BROKER_EXECUTION"
    assert captured["equity_reference"] == 15000.0
    assert captured["profit_trailing_enabled"] is True
    assert result["ownership"]["profile_id"] == "profile-a"
    assert result["execution_enabled"] is True
    assert result["session"]["execution_mode"] == "BROKER_EXECUTION"
    assert result["order_submission_enabled"] is True
    assert result["position_closure_enabled"] is True
    assert result["broker_commands_enabled"] is True
    assert result["broker_entry_armed"] is True



def test_latest_quick_session_route_returns_final_session_without_enabling_execution(monkeypatch):
    expected = {"id": "session-1", "status": "COMPLETED", "net_session_pnl": 30.0}
    monkeypatch.setattr(
        quick_routes, "get_account",
        lambda account_id: {"id": account_id, "enabled": 1, "currency": "USD"},
    )
    monkeypatch.setattr(quick_routes, "get_latest_quick_session", lambda account_id: expected)
    result = quick_routes.read_latest_quick_session("demo-1")
    assert result["session"] == expected
    assert result["execution_enabled"] is False
    assert result["order_submission_enabled"] is False
    assert result["position_closure_enabled"] is False

def test_broker_execution_capabilities_report_demo_readiness_without_session(monkeypatch):
    binding = {"broker": "HEADWAY", "account_id": "6475712", "server_name": "Headway-Demo"}
    bridge = {
        "account_trade_mode": "DEMO",
        "connected": True,
        "authenticated": True,
        "broker_entry_armed": True,
    }
    monkeypatch.setattr(quick_routes, "get_profile_broker", lambda profile_id: binding)
    monkeypatch.setattr(quick_routes, "get_bridge_status", lambda profile_id: bridge)
    monkeypatch.setattr(quick_routes, "_position_management_terminal", lambda *args: True)
    monkeypatch.setattr(quick_routes, "_execution_terminal", lambda *args: True)

    result = quick_routes._broker_execution_capabilities(None, "default")

    assert result["terminal_ready"] is True
    assert result["entry_gate_ready"] is True
    assert result["broker_entry_armed"] is True
    assert result["broker_commands_enabled"] is True
    assert result["execution_enabled"] is False
    assert result["order_submission_enabled"] is False
    assert result["position_closure_enabled"] is False


def test_broker_execution_capabilities_require_verified_terminal_and_entry_permission(monkeypatch):
    session = {"id": "session-1", "status": "RUNNING", "execution_mode": "BROKER_EXECUTION"}
    binding = {"broker": "HEADWAY", "account_id": "6475712", "server_name": "Headway-Demo"}
    bridge = {
        "account_trade_mode": "DEMO",
        "connected": True,
        "authenticated": True,
        "broker_entry_armed": True,
    }
    monkeypatch.setattr(quick_routes, "get_profile_broker", lambda profile_id: binding)
    monkeypatch.setattr(quick_routes, "get_bridge_status", lambda profile_id: bridge)
    monkeypatch.setattr(quick_routes, "_position_management_terminal", lambda *args: True)
    monkeypatch.setattr(quick_routes, "_execution_terminal", lambda *args: True)

    result = quick_routes._broker_execution_capabilities(session, "default")

    assert result["execution_enabled"] is True
    assert result["order_submission_enabled"] is True
    assert result["position_closure_enabled"] is True
    assert result["broker_commands_enabled"] is True
    assert result["broker_entry_armed"] is True



def test_direct_quick_signal_execution_blocks_when_position_manager_is_blocked(monkeypatch):
    from app.services import quick_position_management

    called = {"queue": False}
    monkeypatch.setattr(
        quick_position_management, "process_quick_session_position_exits",
        lambda session_id: {
            "status": "blocked",
            "blocked_positions": [{"position_identifier": "9001", "reason": "costs unavailable"}],
            "decisions": [], "close_commands": [],
        },
    )
    monkeypatch.setattr(
        quick_routes, "queue_quick_session_entry",
        lambda *args, **kwargs: called.update(queue=True),
    )

    with pytest.raises(HTTPException) as error:
        quick_routes.execute_quick_session_signal(
            "session-1",
            quick_routes.QuickSessionEntryRequest(profile_id="default", signal_id="signal-1"),
        )

    assert error.value.status_code == 409
    assert called["queue"] is False


def test_direct_quick_signal_execution_blocks_when_close_is_pending(monkeypatch):
    from app.services import quick_position_management

    monkeypatch.setattr(
        quick_position_management, "process_quick_session_position_exits",
        lambda session_id: {
            "status": "evaluated",
            "blocked_positions": [],
            "decisions": [{"decision": "CLOSE", "reason": "PROFIT_TRAIL"}],
            "close_commands": [{"command_id": "close-1", "state": "QUEUED"}],
        },
    )
    monkeypatch.setattr(
        quick_routes, "queue_quick_session_entry",
        lambda *args, **kwargs: pytest.fail("Entry queue must not be called while a close is pending."),
    )

    with pytest.raises(HTTPException) as error:
        quick_routes.execute_quick_session_signal(
            "session-1",
            quick_routes.QuickSessionEntryRequest(profile_id="default", signal_id="signal-1"),
        )

    assert error.value.status_code == 409


def test_direct_quick_signal_execution_runs_position_preflight_before_queue(monkeypatch):
    from app.services import quick_position_management

    calls = []
    monkeypatch.setattr(
        quick_position_management, "process_quick_session_position_exits",
        lambda session_id: calls.append(("preflight", session_id)) or {
            "status": "evaluated", "blocked_positions": [],
            "decisions": [{"decision": "HOLD"}], "close_commands": [],
        },
    )
    expected = {"command_id": "entry-1", "state": "QUEUED"}
    monkeypatch.setattr(
        quick_routes, "queue_quick_session_entry",
        lambda profile_id, session_id, signal_id:
        calls.append(("queue", profile_id, session_id, signal_id)) or expected,
    )

    result = quick_routes.execute_quick_session_signal(
        "session-1",
        quick_routes.QuickSessionEntryRequest(profile_id="default", signal_id="signal-1"),
    )

    assert result["command"] == expected
    assert calls[0] == ("preflight", "session-1")
    assert calls[1] == ("queue", "default", "session-1", "signal-1")

from fastapi import HTTPException
import pytest

from app.api import quick_routes
from app.api.quick_routes import QuickSessionStartRequest
from app.services import trading_control


@pytest.fixture
def environment_db(tmp_path, monkeypatch):
    monkeypatch.setattr(trading_control, "DATABASE_PATH", tmp_path / "environment.sqlite3")


def test_two_workspaces_keep_virtual_demo_isolated_from_one_mt5_live_terminal(environment_db):
    contract = trading_control.list_account_environments()
    environments = {item["id"]: item for item in contract["environments"]}

    assert set(environments) == {"DEMO", "LIVE"}
    assert environments["DEMO"]["account_type"] == "KITT_VIRTUAL_ACCOUNT"
    assert environments["LIVE"]["account_type"] == "MT5_ACCOUNT_MODE_DISCOVERED"
    assert environments["LIVE"]["broker_orders_enabled"] is True
    assert environments["DEMO"]["binding_scope"] == "INTERNAL_VIRTUAL_LEDGER"
    assert environments["LIVE"]["binding_scope"] == "SINGLE_PROFILE_BOUND_MT5_TERMINAL"
    assert environments["LIVE"]["profile_id"] == "default"
    assert contract["virtual_demo_isolated_from_broker"] is True
    assert contract["broker_demo_real_bindings_separate"] is False
    assert contract["broker_binding_model"] == "SINGLE_PROFILE_MT5_TERMINAL"
    assert environments["LIVE"]["trading_capability_enabled"] is True
    assert environments["LIVE"]["execution_ready"] is False


def test_live_environment_selection_persists(environment_db):
    result = trading_control.select_account_environment("LIVE", "test")
    assert result["selected_environment"] == "LIVE"
    assert trading_control.list_account_environments()["selected_environment"] == "LIVE"


@pytest.mark.parametrize("invalid", ["REAL", "PAPER", "", None])
def test_environment_selection_rejects_unsupported_profiles(environment_db, invalid):
    with pytest.raises(ValueError):
        trading_control.select_account_environment(invalid)


def _broker_demo(monkeypatch, *, mode="DEMO", broker_entry_armed=True):
    binding = {
        "broker": "HEADWAY",
        "account_id": "6475712",
        "server_name": "Headway-Demo",
    }
    bridge = {
        "broker": "HEADWAY",
        "account_id": "6475712",
        "server": "Headway-Demo",
        "account_trade_mode": mode,
        "connected": True,
        "authenticated": True,
        "trading_allowed": True,
        "account_snapshot_usable": True,
        "account_currency": "USD",
        "equity": 15000.0,
        "broker_entry_armed": broker_entry_armed,
        "positions_snapshot_present": True,
        "positions_truncated": False,
        "heartbeat_age_seconds": 1.0,
        "positions": [],
    }
    monkeypatch.setattr(quick_routes, "get_profile_broker", lambda profile_id: binding)
    monkeypatch.setattr(quick_routes, "get_bridge_status", lambda profile_id: bridge)
    monkeypatch.setattr(quick_routes, "ensure_no_unowned_pending_open_commands", lambda *args: None)
    monkeypatch.setattr(
        quick_routes,
        "start_quick_session",
        lambda account_id, profit_target, execution_mode, equity_reference, profit_trailing_enabled=False: {
            "id": "session-demo-live",
            "status": "RUNNING",
            "execution_mode": execution_mode,
            "profit_target": profit_target,
        },
    )
    monkeypatch.setattr(
        quick_routes,
        "bind_quick_session_ownership",
        lambda session_id, profile_id: {"session_id": session_id, "profile_id": profile_id},
    )
    return bridge


def test_broker_demo_quick_session_blocks_entries_when_ea_switch_is_disarmed(monkeypatch):
    _broker_demo(monkeypatch, broker_entry_armed=False)
    payload = QuickSessionStartRequest(
        profit_target=10,
        execution_mode="BROKER_EXECUTION",
        profile_id="default",
    )

    result = quick_routes.create_quick_session("6475712", payload)
    assert result["account_mode"] == "DEMO"
    assert result["execution_enabled"] is False
    assert result["order_submission_enabled"] is False
    assert result["position_closure_enabled"] is True
    assert result["broker_commands_enabled"] is True
    assert result["broker_entry_armed"] is False


def test_broker_demo_quick_session_reports_validation_gate_truthfully(monkeypatch):
    _broker_demo(monkeypatch, broker_entry_armed=True)
    payload = QuickSessionStartRequest(
        profit_target=10,
        execution_mode="BROKER_EXECUTION",
        profile_id="default",
    )

    result = quick_routes.create_quick_session("6475712", payload)

    assert result["account_mode"] == "DEMO"
    assert result["execution_enabled"] is True
    assert result["order_submission_enabled"] is True
    assert result["position_closure_enabled"] is True
    assert result["broker_commands_enabled"] is True
    assert result["broker_entry_armed"] is True


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("account_snapshot_usable", False),
        ("account_id", "different-account"),
        ("server", "Different-Demo-Server"),
        ("broker", "OTHER"),
    ],
)
def test_broker_demo_quick_session_rejects_unusable_or_mismatched_snapshot(monkeypatch, field, value):
    bridge = _broker_demo(monkeypatch, broker_entry_armed=True)
    bridge[field] = value
    payload = QuickSessionStartRequest(
        profit_target=10,
        execution_mode="BROKER_EXECUTION",
        profile_id="default",
    )

    with pytest.raises(HTTPException) as error:
        quick_routes.create_quick_session("6475712", payload)

    assert error.value.status_code == 409
    assert "authenticated, trading-enabled USD MT5 account" in error.value.detail


def test_real_account_can_start_kitt_live_monitor_without_order_permission(monkeypatch):
    _broker_demo(monkeypatch, mode="REAL", broker_entry_armed=True)
    payload = QuickSessionStartRequest(
        profit_target=10,
        execution_mode="BROKER_EXECUTION",
        profile_id="default",
    )

    result = quick_routes.create_quick_session("6475712", payload)
    assert result["account_mode"] == "REAL"
    assert result["execution_enabled"] is True
    assert result["order_submission_enabled"] is True
    assert result["position_closure_enabled"] is True

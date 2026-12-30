import pytest

from app.live import execution_commands


def test_mt5_broker_execution_capability_is_available():
    assert execution_commands.BROKER_COMMANDS_ENABLED is True
    assert execution_commands.BROKER_ORDER_SUBMISSION_ENABLED is True
    assert execution_commands.QUICK_ENTRY_SUBMISSION_ENABLED is True
    execution_commands._require_broker_commands_enabled()


def test_shared_broker_terminal_accepts_demo_and_real_account_modes(monkeypatch):
    monkeypatch.setattr(execution_commands, "_matching_terminal", lambda binding, bridge: True)
    binding = {"broker": "HEADWAY", "account_id": "123", "server_name": "Headway-Live"}
    bridge = {
        "account_trade_mode": "REAL",
        "server": "Headway-Live",
        "account_snapshot_usable": True,
        "trading_allowed": True,
    }
    assert execution_commands._position_management_terminal("default", binding, bridge) is True

    demo = {**bridge, "account_trade_mode": "DEMO", "server": "Headway-Demo"}
    assert execution_commands._position_management_terminal("default", binding, demo) is True
    assert execution_commands._position_management_terminal(
        "default", binding, {**bridge, "account_snapshot_usable": False}
    ) is False
    assert execution_commands._position_management_terminal(
        "default", binding, {**bridge, "trading_allowed": False}
    ) is False


def test_mt5_reported_account_mode_is_authoritative_not_server_name(monkeypatch):
    monkeypatch.setattr(execution_commands, "_matching_terminal", lambda binding, bridge: True)
    binding = {"broker": "HEADWAY", "account_id": "123", "server_name": "Headway-Demo"}
    bridge = {
        "account_trade_mode": "REAL",
        "server": "Headway-Demo",
        "account_snapshot_usable": True,
        "trading_allowed": True,
    }
    assert execution_commands._position_management_terminal("default", binding, bridge) is True


def test_broker_entry_requires_authenticated_terminal_and_unified_ea_switch(monkeypatch):
    monkeypatch.setattr(execution_commands, "_matching_terminal", lambda binding, bridge: True)
    binding = {"broker": "HEADWAY", "account_id": "123", "server_name": "Headway-Demo"}
    bridge = {
        "account_trade_mode": "DEMO",
        "server": "Headway-Demo",
        "account_snapshot_usable": True,
        "positions_snapshot_present": True,
        "positions_truncated": False,
        "heartbeat_age_seconds": 1.0,
        "trading_allowed": True,
        "broker_entry_armed": True,
    }
    assert execution_commands._execution_terminal("default", binding, bridge) is True
    assert execution_commands._execution_terminal(
        "default", binding, {**bridge, "broker_entry_armed": False}
    ) is False


@pytest.mark.parametrize(
    "overrides",
    [
        {"positions_snapshot_present": False},
        {"positions_truncated": True},
        {"heartbeat_age_seconds": 21.0},
        {"heartbeat_age_seconds": None},
    ],
)
def test_broker_entry_requires_fresh_complete_position_snapshot(monkeypatch, overrides):
    monkeypatch.setattr(execution_commands, "_matching_terminal", lambda binding, bridge: True)
    binding = {"broker": "HEADWAY", "account_id": "123", "server_name": "Headway-Demo"}
    bridge = {
        "account_trade_mode": "DEMO",
        "server": "Headway-Demo",
        "account_snapshot_usable": True,
        "positions_snapshot_present": True,
        "positions_truncated": False,
        "heartbeat_age_seconds": 1.0,
        "trading_allowed": True,
        "broker_entry_armed": True,
        **overrides,
    }
    assert execution_commands._execution_terminal("default", binding, bridge) is False


def test_mt5_command_poll_validates_request_shape_before_account_access():
    with pytest.raises(ValueError, match="stable terminal instance ID"):
        execution_commands.poll_demo_execution_commands(
            "default", terminal_id="", limit=1
        )
    with pytest.raises(ValueError, match="poll limit"):
        execution_commands.poll_demo_execution_commands(
            "default", terminal_id="terminal-123", limit=0
        )

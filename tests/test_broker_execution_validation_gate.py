import pytest

from app.live import execution_commands


def test_mt5_broker_execution_capability_is_available():
    assert execution_commands.BROKER_COMMANDS_ENABLED is True
    execution_commands._require_broker_commands_enabled()


def test_real_terminal_requires_verified_real_account_and_matching_identity(monkeypatch):
    monkeypatch.setattr(execution_commands, "_matching_terminal", lambda binding, bridge: True)
    binding = {"broker": "HEADWAY", "account_id": "123", "server_name": "Headway-Live"}
    bridge = {
        "account_trade_mode": "REAL",
        "server": "Headway-Live",
        "account_snapshot_usable": True,
        "trading_allowed": True,
    }
    assert execution_commands._live_terminal(binding, bridge) is True

    demo = {**bridge, "account_trade_mode": "DEMO", "server": "Headway-Demo"}
    assert execution_commands._live_terminal(binding, demo) is False
    assert execution_commands._live_terminal(
        binding, {**bridge, "account_snapshot_usable": False}
    ) is False
    assert execution_commands._live_terminal(
        binding, {**bridge, "trading_allowed": False}
    ) is False


def test_real_terminal_rejects_demo_named_server_even_if_mode_claims_real(monkeypatch):
    monkeypatch.setattr(execution_commands, "_matching_terminal", lambda binding, bridge: True)
    binding = {"broker": "HEADWAY", "account_id": "123", "server_name": "Headway-Demo"}
    bridge = {
        "account_trade_mode": "REAL",
        "server": "Headway-Demo",
        "account_snapshot_usable": True,
        "trading_allowed": True,
    }
    assert execution_commands._live_terminal(binding, bridge) is False


def test_demo_entry_requires_authenticated_terminal_and_ea_switch(monkeypatch):
    monkeypatch.setattr(execution_commands, "_matching_terminal", lambda binding, bridge: True)
    binding = {"broker": "HEADWAY", "account_id": "123", "server_name": "Headway-Demo"}
    bridge = {
        "account_trade_mode": "DEMO",
        "server": "Headway-Demo",
        "account_snapshot_usable": True,
        "trading_allowed": True,
        "demo_entry_armed": True,
    }
    assert execution_commands._demo_entry_terminal(binding, bridge) is True
    assert execution_commands._demo_entry_terminal(
        binding, {**bridge, "demo_entry_armed": False}
    ) is False


def test_mt5_command_poll_validates_request_shape_before_account_access():
    with pytest.raises(ValueError, match="stable terminal instance ID"):
        execution_commands.poll_demo_execution_commands(
            "default", terminal_id="", limit=1
        )
    with pytest.raises(ValueError, match="poll limit"):
        execution_commands.poll_demo_execution_commands(
            "default", terminal_id="terminal-123", limit=0
        )

from pathlib import Path

from app.live import execution_commands


def test_real_mt5_account_never_passes_backend_execution_gate(monkeypatch):
    binding = {
        "broker": "HEADWAY",
        "account_id": "6475712",
        "server_name": "Headway-Live",
    }
    bridge = {
        "broker": "HEADWAY",
        "account_id": "6475712",
        "server": "Headway-Live",
        "account_trade_mode": "REAL",
        "account_snapshot_usable": True,
        "trading_allowed": True,
        "connected": True,
        "authenticated": True,
    }

    monkeypatch.setattr(
        execution_commands, "read_live_quick_execution_permission",
        lambda *_args, **_kwargs: {"armed": True},
    )

    assert execution_commands._live_terminal(binding, bridge) is False
    assert execution_commands._position_management_terminal(
        "default", binding, bridge
    ) is False
    assert execution_commands._execution_terminal(
        "default", binding, bridge
    ) is False
    poll = execution_commands.poll_demo_execution_commands(
        "default", terminal_id="terminal-real"
    )
    assert poll["commands"] == []
    assert poll["order_submission_enabled"] is False


def test_verified_demo_mt5_account_remains_eligible_for_execution(monkeypatch):
    binding = {
        "broker": "HEADWAY",
        "account_id": "6475712",
        "server_name": "Headway-Demo",
    }
    bridge = {
        "broker": "HEADWAY",
        "account_id": "6475712",
        "server": "Headway-Demo",
        "account_trade_mode": "DEMO",
        "account_snapshot_usable": True,
        "trading_allowed": True,
        "connected": True,
        "authenticated": True,
        "demo_entry_armed": True,
    }
    monkeypatch.setattr(execution_commands, "_matching_terminal", lambda *_: True)

    assert execution_commands._demo_terminal(binding, bridge) is True
    assert execution_commands._position_management_terminal(
        "default", binding, bridge
    ) is True
    assert execution_commands._execution_terminal(
        "default", binding, bridge
    ) is True



def test_demo_entry_gate_fails_closed_when_ea_switch_is_off_or_missing(monkeypatch):
    binding = {
        "broker": "HEADWAY",
        "account_id": "6475712",
        "server_name": "Headway-Demo",
    }
    base_bridge = {
        "broker": "HEADWAY",
        "account_id": "6475712",
        "server": "Headway-Demo",
        "account_trade_mode": "DEMO",
        "account_snapshot_usable": True,
        "trading_allowed": True,
        "connected": True,
        "authenticated": True,
    }
    monkeypatch.setattr(execution_commands, "_matching_terminal", lambda *_: True)

    assert execution_commands._position_management_terminal(
        "default", binding, base_bridge
    ) is True
    assert execution_commands._execution_terminal(
        "default", binding, base_bridge
    ) is False

    disarmed_bridge = {**base_bridge, "demo_entry_armed": False}
    assert execution_commands._execution_terminal(
        "default", binding, disarmed_bridge
    ) is False

    armed_bridge = {**base_bridge, "demo_entry_armed": True}
    assert execution_commands._execution_terminal(
        "default", binding, armed_bridge
    ) is True



def test_shared_demo_entry_gate_blocks_both_quick_and_long_paths(monkeypatch):
    binding = {
        "broker": "HEADWAY",
        "account_id": "6475712",
        "server_name": "Headway-Demo",
    }
    bridge = {
        "broker": "HEADWAY",
        "account_id": "6475712",
        "server": "Headway-Demo",
        "account_trade_mode": "DEMO",
        "account_snapshot_usable": True,
        "trading_allowed": True,
        "connected": True,
        "authenticated": True,
    }
    monkeypatch.setattr(execution_commands, "_matching_terminal", lambda *_: True)

    assert execution_commands._demo_entry_terminal(binding, bridge) is False
    bridge["demo_entry_armed"] = True
    assert execution_commands._demo_entry_terminal(binding, bridge) is True

def test_mql5_heartbeat_reports_demo_entry_switch_state():
    source = (
        Path(execution_commands.__file__).resolve().parents[2]
        / "bridge_agent"
        / "mql5"
        / "KITT_Telemetry_Bridge.mq5"
    ).read_text(encoding="utf-8")

    assert "demo_entry_armed" in source
    assert '(EnableDemoOrderExecution ? "true" : "false")' in source

def test_mql5_terminal_boundary_has_no_real_account_order_path():
    source = (
        Path(execution_commands.__file__).resolve().parents[2]
        / "bridge_agent"
        / "mql5"
        / "KITT_DemoExecution.mqh"
    ).read_text(encoding="utf-8")

    assert "ACCOUNT_TRADE_MODE_REAL" not in source
    assert "live_ok" not in source
    assert "return demo_account && account_identity && terminal_ready;" in source



def test_real_mt5_account_cannot_poll_execution_commands(monkeypatch):
    binding = {
        "broker": "HEADWAY",
        "account_id": "6475712",
        "server_name": "Headway-Live",
    }
    bridge = {
        "broker": "HEADWAY",
        "account_id": "6475712",
        "server": "Headway-Live",
        "account_trade_mode": "REAL",
        "account_snapshot_usable": True,
        "trading_allowed": True,
        "connected": True,
        "authenticated": True,
    }
    monkeypatch.setattr(execution_commands, "get_profile_broker", lambda *_: binding)
    monkeypatch.setattr(execution_commands, "get_bridge_status", lambda *_: bridge)

    result = execution_commands.poll_demo_execution_commands(
        "default", terminal_id="verified-real-terminal"
    )
    assert result["status"] == "blocked"
    assert result["commands"] == []
    assert result["count"] == 0
    assert result["order_submission_enabled"] is False
    assert result["position_management_enabled"] is False

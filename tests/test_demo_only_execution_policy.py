from pathlib import Path

from app.live import execution_commands


def _real_account():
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
        "live_entry_capable": True,
        "live_long_entry_capable": True,
    }
    return binding, bridge


def test_real_mt5_terminal_is_supported_but_new_entries_need_explicit_permission(monkeypatch):
    binding, bridge = _real_account()
    monkeypatch.setattr(execution_commands, "_matching_terminal", lambda *_: True)
    monkeypatch.setattr(
        execution_commands, "read_live_quick_execution_permission",
        lambda *_args, **_kwargs: {"armed": False, "risk_percent": 0.25},
    )
    assert execution_commands._live_terminal(binding, bridge) is True
    assert execution_commands._position_management_terminal("default", binding, bridge) is True
    assert execution_commands._execution_terminal("default", binding, bridge) is False


def test_real_mt5_entry_requires_explicit_quick_permission(monkeypatch):
    binding, bridge = _real_account()
    monkeypatch.setattr(execution_commands, "_matching_terminal", lambda *_: True)
    monkeypatch.setattr(
        execution_commands, "read_live_quick_execution_permission",
        lambda *_args, **_kwargs: {"armed": True, "risk_percent": 0.20},
    )
    assert execution_commands._execution_terminal("default", binding, bridge) is True


def test_real_terminal_rejects_demo_mode_or_unusable_snapshot(monkeypatch):
    binding, bridge = _real_account()
    monkeypatch.setattr(execution_commands, "_matching_terminal", lambda *_: True)
    assert execution_commands._live_terminal(
        binding, {**bridge, "account_trade_mode": "DEMO", "server": "Headway-Demo"}
    ) is False
    assert execution_commands._live_terminal(binding, {**bridge, "account_snapshot_usable": False}) is False
    assert execution_commands._live_terminal(binding, {**bridge, "trading_allowed": False}) is False


def test_verified_demo_mt5_account_remains_eligible_for_execution(monkeypatch):
    binding = {
        "broker": "HEADWAY", "account_id": "6475712", "server_name": "Headway-Demo",
    }
    bridge = {
        "broker": "HEADWAY", "account_id": "6475712", "server": "Headway-Demo",
        "account_trade_mode": "DEMO", "account_snapshot_usable": True,
        "trading_allowed": True, "connected": True, "authenticated": True,
        "demo_entry_armed": True,
    }
    monkeypatch.setattr(execution_commands, "_matching_terminal", lambda *_: True)
    assert execution_commands._demo_terminal(binding, bridge) is True
    assert execution_commands._position_management_terminal("default", binding, bridge) is True
    assert execution_commands._execution_terminal("default", binding, bridge) is True


def test_demo_entry_gate_fails_closed_when_ea_switch_is_off_or_missing(monkeypatch):
    binding = {
        "broker": "HEADWAY", "account_id": "6475712", "server_name": "Headway-Demo",
    }
    bridge = {
        "broker": "HEADWAY", "account_id": "6475712", "server": "Headway-Demo",
        "account_trade_mode": "DEMO", "account_snapshot_usable": True,
        "trading_allowed": True, "connected": True, "authenticated": True,
    }
    monkeypatch.setattr(execution_commands, "_matching_terminal", lambda *_: True)
    assert execution_commands._position_management_terminal("default", binding, bridge) is True
    assert execution_commands._execution_terminal("default", binding, bridge) is False
    assert execution_commands._execution_terminal(
        "default", binding, {**bridge, "demo_entry_armed": False}
    ) is False
    assert execution_commands._execution_terminal(
        "default", binding, {**bridge, "demo_entry_armed": True}
    ) is True


def test_mql5_heartbeat_reports_account_mode_execution_switches():
    root = Path(execution_commands.__file__).resolve().parents[2]
    source = (root / "bridge_agent" / "mql5" / "KITT_Telemetry_Bridge.mq5").read_text(encoding="utf-8")
    assert "demo_entry_armed" in source
    assert "live_entry_capable" in source
    assert "live_long_entry_capable" in source
    assert '(EnableDemoOrderExecution ? "true" : "false")' in source


def test_mql5_terminal_boundary_supports_both_verified_account_modes_and_utc_expiry():
    root = Path(execution_commands.__file__).resolve().parents[2]
    source = (root / "bridge_agent" / "mql5" / "KITT_DemoExecution.mqh").read_text(encoding="utf-8")
    assert "ACCOUNT_TRADE_MODE_REAL" in source
    assert "EnableLiveOrderExecution" in source
    assert "EnableLiveLongExecution" in source
    assert "expires -= (TimeLocal()-TimeGMT())" not in source

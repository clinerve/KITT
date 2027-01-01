from pathlib import Path

import pytest

from app.live import execution_commands


def _broker_account(mode="REAL", server="Headway-Live", *, entry_armed=True):
    binding = {
        "broker": "HEADWAY",
        "account_id": "6475712",
        "server_name": server,
    }
    bridge = {
        "broker": "HEADWAY",
        "account_id": "6475712",
        "server": server,
        "account_trade_mode": mode,
        "account_snapshot_usable": True,
        "trading_allowed": True,
        "connected": True,
        "authenticated": True,
        "broker_entry_armed": entry_armed,
        "positions_snapshot_present": True,
        "positions_truncated": False,
        "heartbeat_age_seconds": 1.0,
    }
    return binding, bridge


@pytest.mark.parametrize("mode,server", [("DEMO", "Headway-Demo"), ("REAL", "Headway-Live")])
def test_same_live_execution_path_accepts_both_mt5_account_modes(monkeypatch, mode, server):
    binding, bridge = _broker_account(mode, server)
    monkeypatch.setattr(execution_commands, "_matching_terminal", lambda *_: True)
    assert execution_commands._position_management_terminal("default", binding, bridge) is True
    assert execution_commands._execution_terminal("default", binding, bridge) is True


@pytest.mark.parametrize("mode,server", [("DEMO", "Headway-Demo"), ("REAL", "Headway-Live")])
def test_unified_broker_entry_switch_controls_new_entries_for_both_modes(monkeypatch, mode, server):
    binding, bridge = _broker_account(mode, server, entry_armed=False)
    monkeypatch.setattr(execution_commands, "_matching_terminal", lambda *_: True)
    assert execution_commands._position_management_terminal("default", binding, bridge) is True
    assert execution_commands._execution_terminal("default", binding, bridge) is False
    assert execution_commands._execution_terminal(
        "default", binding, {**bridge, "broker_entry_armed": True}
    ) is True


def test_mt5_account_mode_is_authoritative_not_server_name(monkeypatch):
    binding, bridge = _broker_account("DEMO", "Headway-Production")
    monkeypatch.setattr(execution_commands, "_matching_terminal", lambda *_: True)
    assert execution_commands._position_management_terminal("default", binding, bridge) is True
    assert execution_commands._execution_terminal("default", binding, bridge) is True


def test_unknown_account_mode_or_unusable_snapshot_is_rejected(monkeypatch):
    binding, bridge = _broker_account("UNKNOWN", "Headway-Unknown")
    monkeypatch.setattr(execution_commands, "_matching_terminal", lambda *_: True)
    assert execution_commands._position_management_terminal("default", binding, bridge) is False
    assert execution_commands._execution_terminal("default", binding, bridge) is False
    binding, bridge = _broker_account("REAL", "Headway-Live")
    assert execution_commands._position_management_terminal(
        "default", binding, {**bridge, "account_snapshot_usable": False}
    ) is False


def test_mql5_heartbeat_reports_one_account_agnostic_entry_switch():
    root = Path(execution_commands.__file__).resolve().parents[2]
    source = (root / "bridge_agent" / "mql5" / "KITT_Telemetry_Bridge.mq5").read_text(encoding="utf-8")
    assert "broker_entry_armed" in source
    assert "EnableBrokerOrderExecution" in source
    assert "EnableDemoOrderExecution" not in source
    assert "EnableLiveOrderExecution" not in source
    assert "EnableLiveLongExecution" not in source


def test_mql5_execution_boundary_uses_one_path_for_demo_and_real():
    root = Path(execution_commands.__file__).resolve().parents[2]
    source = (root / "bridge_agent" / "mql5" / "KITT_DemoExecution.mqh").read_text(encoding="utf-8")
    assert "ACCOUNT_TRADE_MODE_DEMO" in source
    assert "ACCOUNT_TRADE_MODE_REAL" in source
    assert "EnableBrokerOrderExecution" in source
    assert "EnableDemoOrderExecution" not in source
    assert "EnableLiveOrderExecution" not in source
    assert "EnableLiveLongExecution" not in source
    assert "EnableDemoPositionManagement" not in source
    assert "EnableLivePositionManagement" not in source
    assert "StringFind(server" not in source
    management = source[source.index("bool KITT_PositionManagementAllowed"):source.index("string KITT_TerminalInstanceId")]
    assert "EnableBrokerOrderExecution" not in management
    assert "expires -= (TimeLocal()-TimeGMT())" not in source


def test_live_recovery_readiness_accepts_both_mt5_account_modes():
    root = Path(execution_commands.__file__).resolve().parents[2]
    source = (root / "app" / "api" / "live_routes.py").read_text(encoding="utf-8")
    assert 'current_bridge.get("account_trade_mode") not in {"DEMO", "REAL"}' in source
    assert "DEMO_ACCOUNT_REQUIRED_FOR_BROKER_ENTRY" not in source


def test_scheduler_status_reports_the_actual_broker_submission_gate():
    root = Path(execution_commands.__file__).resolve().parents[2]
    source = (root / "app" / "services" / "research_schedule_worker.py").read_text(encoding="utf-8")
    status = source[source.index("def status(self)") : source.index("def poll_once(self)")]
    virtual_demo_dispatch = source[source.index("def _dispatch_quick_demo_setup") : source.index("def _publish_long_candidate")]
    assert '"broker_orders_enabled": broker_orders_enabled' in status
    assert '"broker_orders_enabled": False' in virtual_demo_dispatch

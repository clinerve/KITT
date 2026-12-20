import sqlite3

import pytest

from app.services import trading_control


def test_environment_selection_defaults_to_demo_and_persists(monkeypatch, tmp_path):
    path = tmp_path / "control.db"
    monkeypatch.setattr(trading_control, "DATABASE_PATH", path)

    initial = trading_control.list_account_environments()
    assert initial["selected_environment"] == "DEMO"
    assert initial["environments"][0]["selectable"] is True

    result = trading_control.select_account_environment(
        "demo", "Operator confirmed DEMO mode"
    )
    assert result["selected_environment"] == "DEMO"
    assert trading_control.list_account_environments()["selected_environment"] == "DEMO"


def test_live_environment_is_selectable_but_not_executable(monkeypatch, tmp_path):
    path = tmp_path / "control.db"
    monkeypatch.setattr(trading_control, "DATABASE_PATH", path)

    result = trading_control.select_account_environment(
        "LIVE", "Operator opened LIVE workspace"
    )

    assert result["selected_environment"] == "LIVE"
    live = next(item for item in result["environments"] if item["id"] == "LIVE")
    assert live["available"] is True
    assert live["selectable"] is True
    assert live["trading_capability_enabled"] is False
    assert live["execution_ready"] is False
    assert live["connection_status"] == "TELEMETRY_ONLY"
    assert live["broker_orders_enabled"] is False
    assert live["profile_id"] == "real-live"
    assert live["binding_scope"] == "PROFILE_BOUND_MT5_TERMINAL"
    assert result["account_data_isolated"] is True
    assert result["broker_demo_real_bindings_separate"] is True
    assert result["broker_binding_model"] == "PROFILE_SCOPED_MT5_TERMINALS"
    demo_live = next(item for item in result["environments"] if item["id"] == "DEMO_LIVE")
    assert demo_live["account_type"] == "BROKER_DEMO_ACCOUNT"
    assert demo_live["profile_id"] == "default"
    assert demo_live["binding_scope"] == "PROFILE_BOUND_MT5_TERMINAL"
    assert demo_live["trading_capability_enabled"] is True
    assert demo_live["broker_orders_enabled"] is False
    assert trading_control.list_account_environments()["selected_environment"] == "LIVE"

    # Switching back to DEMO remains explicit and persistent.
    demo = trading_control.select_account_environment("DEMO")
    assert demo["selected_environment"] == "DEMO"


def test_demo_live_environment_is_selectable_but_requires_broker_gates(monkeypatch, tmp_path):
    monkeypatch.setattr(trading_control, "DATABASE_PATH", tmp_path / "control.db")
    result = trading_control.select_account_environment("DEMO_LIVE", "Open broker Demo workspace")
    demo_live = next(item for item in result["environments"] if item["id"] == "DEMO_LIVE")
    assert result["selected_environment"] == "DEMO_LIVE"
    assert demo_live["selectable"] is True
    assert demo_live["account_type"] == "BROKER_DEMO_ACCOUNT"
    assert demo_live["execution_ready"] is False
    assert demo_live["broker_orders_enabled"] is False


def test_invalid_environment_is_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(trading_control, "DATABASE_PATH", tmp_path / "control.db")
    with pytest.raises(ValueError, match="Environment must be DEMO, DEMO_LIVE or LIVE"):
        trading_control.select_account_environment("PAPER")

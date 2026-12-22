import sqlite3

import pytest

from app.services import trading_control


def test_environment_selection_defaults_to_demo_and_persists(monkeypatch, tmp_path):
    path = tmp_path / "control.db"
    monkeypatch.setattr(trading_control, "DATABASE_PATH", path)

    initial = trading_control.list_account_environments()
    assert initial["selected_environment"] == "DEMO"
    assert [item["id"] for item in initial["environments"]] == ["DEMO", "LIVE"]
    assert initial["environments"][0]["selectable"] is True

    result = trading_control.select_account_environment(
        "demo", "Operator confirmed DEMO mode"
    )
    assert result["selected_environment"] == "DEMO"
    assert trading_control.list_account_environments()["selected_environment"] == "DEMO"


def test_live_is_one_workspace_and_mt5_account_mode_is_discovered(monkeypatch, tmp_path):
    path = tmp_path / "control.db"
    monkeypatch.setattr(trading_control, "DATABASE_PATH", path)

    result = trading_control.select_account_environment(
        "LIVE", "Operator opened KITT Live"
    )

    assert result["selected_environment"] == "LIVE"
    assert [item["id"] for item in result["environments"]] == ["DEMO", "LIVE"]
    live = next(item for item in result["environments"] if item["id"] == "LIVE")
    assert live["available"] is True
    assert live["selectable"] is True
    assert live["trading_capability_enabled"] is True
    assert live["execution_ready"] is False
    assert live["account_type"] == "MT5_ACCOUNT_MODE_DISCOVERED"
    assert live["connection_status"] == "MT5_CONNECTION_REQUIRED"
    assert live["broker_orders_enabled"] is False
    assert live["profile_id"] == "default"
    assert live["binding_scope"] == "SINGLE_PROFILE_BOUND_MT5_TERMINAL"
    assert result["account_data_isolated"] is True
    assert result["broker_demo_real_bindings_separate"] is False
    assert result["broker_binding_model"] == "SINGLE_PROFILE_MT5_TERMINAL"
    assert trading_control.list_account_environments()["selected_environment"] == "LIVE"

    demo = trading_control.select_account_environment("DEMO")
    assert demo["selected_environment"] == "DEMO"


def test_legacy_demo_live_selection_migrates_to_live(monkeypatch, tmp_path):
    path = tmp_path / "control.db"
    monkeypatch.setattr(trading_control, "DATABASE_PATH", path)
    trading_control.initialise_environment_schema()
    with trading_control.connection() as db:
        db.execute(
            "UPDATE kitt_environment_control SET selected_environment='DEMO_LIVE' WHERE id=1"
        )
        db.commit()

    result = trading_control.list_account_environments()
    assert result["selected_environment"] == "LIVE"
    assert [item["id"] for item in result["environments"]] == ["DEMO", "LIVE"]
    with trading_control.connection() as db:
        stored = db.execute(
            "SELECT selected_environment FROM kitt_environment_control WHERE id=1"
        ).fetchone()["selected_environment"]
    assert stored == "LIVE"


def test_invalid_environment_is_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(trading_control, "DATABASE_PATH", tmp_path / "control.db")
    with pytest.raises(ValueError, match="Environment must be DEMO or LIVE"):
        trading_control.select_account_environment("PAPER")
    with pytest.raises(ValueError, match="Environment must be DEMO or LIVE"):
        trading_control.select_account_environment("DEMO_LIVE")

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
    assert live["trading_capability_enabled"] is True
    assert live["execution_ready"] is False
    assert live["broker_orders_enabled"] is False
    assert trading_control.list_account_environments()["selected_environment"] == "LIVE"

    # Switching back to DEMO remains explicit and persistent.
    demo = trading_control.select_account_environment("DEMO")
    assert demo["selected_environment"] == "DEMO"


def test_invalid_environment_is_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(trading_control, "DATABASE_PATH", tmp_path / "control.db")
    with pytest.raises(ValueError, match="Environment must be DEMO or LIVE"):
        trading_control.select_account_environment("PAPER")

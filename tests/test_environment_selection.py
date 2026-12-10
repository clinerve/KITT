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


def test_live_environment_selection_fails_closed(monkeypatch, tmp_path):
    path = tmp_path / "control.db"
    monkeypatch.setattr(trading_control, "DATABASE_PATH", path)

    with pytest.raises(ValueError, match="LIVE environment is not selectable"):
        trading_control.select_account_environment("LIVE")

    result = trading_control.list_account_environments()
    assert result["selected_environment"] == "DEMO"
    live = next(item for item in result["environments"] if item["id"] == "LIVE")
    assert live["available"] is False
    assert live["selectable"] is False
    assert live["broker_orders_enabled"] is False


def test_invalid_environment_is_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(trading_control, "DATABASE_PATH", tmp_path / "control.db")
    with pytest.raises(ValueError, match="Environment must be DEMO or LIVE"):
        trading_control.select_account_environment("PAPER")

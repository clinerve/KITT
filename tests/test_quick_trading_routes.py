import pytest
from fastapi import HTTPException

from app.api import quick_routes


def test_start_quick_session_is_monitoring_only(monkeypatch):
    monkeypatch.setattr(
        quick_routes,
        "get_account",
        lambda account_id: {"id": account_id, "enabled": 1, "currency": "USD"},
    )
    expected = {"id": "session-1", "status": "RUNNING"}
    monkeypatch.setattr(quick_routes, "start_quick_session", lambda account_id, target: expected)

    result = quick_routes.create_quick_session(
        "demo-1",
        quick_routes.QuickSessionStartRequest(profit_target=250),
    )

    assert result["session"] == expected
    assert result["execution_enabled"] is False
    assert "monitoring-only" in result["message"]


def test_start_quick_session_requires_active_demo_account(monkeypatch):
    monkeypatch.setattr(quick_routes, "get_account", lambda account_id: None)

    with pytest.raises(HTTPException) as error:
        quick_routes.create_quick_session(
            "missing",
            quick_routes.QuickSessionStartRequest(profit_target=10),
        )

    assert error.value.status_code == 404


def test_start_quick_session_requires_usd_account(monkeypatch):
    monkeypatch.setattr(
        quick_routes,
        "get_account",
        lambda account_id: {"id": account_id, "enabled": 1, "currency": "NGN"},
    )

    with pytest.raises(HTTPException) as error:
        quick_routes.create_quick_session(
            "demo-1",
            quick_routes.QuickSessionStartRequest(profit_target=10),
        )

    assert error.value.status_code == 409


def test_start_quick_session_maps_active_session_conflict(monkeypatch):
    monkeypatch.setattr(
        quick_routes,
        "get_account",
        lambda account_id: {"id": account_id, "enabled": 1, "currency": "USD"},
    )

    def reject_duplicate(account_id, target):
        raise ValueError("This account already has an active Quick Trading session.")

    monkeypatch.setattr(quick_routes, "start_quick_session", reject_duplicate)

    with pytest.raises(HTTPException) as error:
        quick_routes.create_quick_session(
            "demo-1",
            quick_routes.QuickSessionStartRequest(profit_target=10),
        )

    assert error.value.status_code == 409


def test_active_session_endpoint_returns_monitoring_only(monkeypatch):
    expected = {"id": "session-1", "status": "RUNNING"}
    monkeypatch.setattr(
        quick_routes,
        "get_account",
        lambda account_id: {"id": account_id, "enabled": 1, "currency": "USD"},
    )
    monkeypatch.setattr(quick_routes, "get_active_quick_session", lambda account_id: expected)

    result = quick_routes.read_active_quick_session("demo-1")

    assert result["session"] == expected
    assert result["execution_enabled"] is False


def test_session_detail_returns_not_found(monkeypatch):
    monkeypatch.setattr(quick_routes, "get_quick_session", lambda session_id: None)

    with pytest.raises(HTTPException) as error:
        quick_routes.read_quick_session("missing")

    assert error.value.status_code == 404

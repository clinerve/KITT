"""Regression tests for broker profile status derived from MT5 bridge telemetry."""

from app.db import database
from app.live import bridge as bridge_module
from app.live.accounts import (
    bind_profile_broker,
    get_profile_broker,
    initialise_broker_profile_schema,
)


def _bridge_status(**overrides):
    status = {
        "status": "CONNECTED",
        "connected": True,
        "authenticated": True,
        "heartbeat_age_seconds": 4.5,
        "account_snapshot_usable": True,
        "account_trade_mode": "DEMO",
        "order_submission_enabled": False,
    }
    status.update(overrides)
    return status


def test_profile_status_reports_authenticated_mt5_bridge_as_connected(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "broker-status.db")
    initialise_broker_profile_schema()
    monkeypatch.setattr(
        bridge_module, "get_bridge_status",
        lambda profile_id: _bridge_status(),
    )

    binding = bind_profile_broker(
        "status-connected", "HEADWAY", "6475712", server_name="Headway-Demo",
    )

    assert binding["connection_status"] == "CONNECTED"
    assert binding["connected"] is True
    assert binding["authenticated"] is True
    assert binding["bridge_status"] == "CONNECTED"
    assert binding["bridge_transport"] == "MT5"
    assert binding["account_snapshot_usable"] is True
    assert binding["account_trade_mode"] == "DEMO"
    assert binding["provider_adapter_status"] == "NOT_IMPLEMENTED"
    assert binding["order_submission_enabled"] is False
    assert get_profile_broker("status-connected")["connected"] is True


def test_profile_status_does_not_report_stale_heartbeat_as_connected(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "broker-stale.db")
    initialise_broker_profile_schema()
    monkeypatch.setattr(
        bridge_module, "get_bridge_status",
        lambda profile_id: _bridge_status(
            status="STALE_OR_DISCONNECTED",
            connected=False,
            authenticated=False,
            heartbeat_age_seconds=120.0,
            account_snapshot_usable=False,
        ),
    )

    bind_profile_broker(
        "status-stale", "HEADWAY", "6475712", server_name="Headway-Demo",
    )
    binding = get_profile_broker("status-stale")

    assert binding["connection_status"] == "NOT_CONNECTED"
    assert binding["connected"] is False
    assert binding["bridge_status"] == "STALE_OR_DISCONNECTED"
    assert binding["account_snapshot_usable"] is False
    assert binding["order_submission_enabled"] is False


def test_profile_status_surfaces_binding_mismatch_as_error(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "broker-mismatch.db")
    initialise_broker_profile_schema()
    monkeypatch.setattr(
        bridge_module, "get_bridge_status",
        lambda profile_id: _bridge_status(
            status="PROFILE_BINDING_MISMATCH",
            connected=False,
            authenticated=False,
            account_snapshot_usable=False,
        ),
    )

    bind_profile_broker(
        "status-mismatch", "HEADWAY", "6475712", server_name="Headway-Demo",
    )
    binding = get_profile_broker("status-mismatch")

    assert binding["connection_status"] == "ERROR"
    assert binding["connected"] is False
    assert binding["bridge_status"] == "PROFILE_BINDING_MISMATCH"
    assert binding["order_submission_enabled"] is False


def test_unconfigured_profile_does_not_claim_bridge_connection(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "broker-unconfigured.db")
    initialise_broker_profile_schema()
    monkeypatch.setattr(
        bridge_module, "get_bridge_status",
        lambda profile_id: (_ for _ in ()).throw(AssertionError("bridge must not be queried")),
    )

    binding = get_profile_broker("not-configured")

    assert binding["connection_status"] == "NOT_CONFIGURED"
    assert binding["connected"] is False
    assert binding["order_submission_enabled"] is False

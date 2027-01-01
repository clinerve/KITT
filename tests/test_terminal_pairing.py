"""Regression coverage for automatic, identity-verified MT5 telemetry pairing."""
import uuid

import pytest
from fastapi import HTTPException

from app.db.database import get_connection
from app.live.accounts import (
    bind_profile_broker,
    get_profile_broker_binding,
    initialise_broker_profile_schema,
)
from app.live.pairing import (
    create_terminal_discovery,
    initialise_terminal_pairing_schema,
    list_pending_terminal_discoveries,
)


@pytest.fixture
def pairing_profile():
    profile_id = "pairing-test-" + uuid.uuid4().hex
    initialise_broker_profile_schema()
    initialise_terminal_pairing_schema()
    yield profile_id
    with get_connection() as db:
        db.execute("DELETE FROM live_terminal_pairing_audit WHERE profile_id=?", (profile_id,))
        db.execute("DELETE FROM live_terminal_discoveries WHERE profile_id=?", (profile_id,))
        db.execute("DELETE FROM live_broker_profiles WHERE profile_id=?", (profile_id,))


def identity(**overrides):
    value = {
        "broker": "HEADWAY",
        "account_id": "demo-123456",
        "terminal_id": "terminal-instance-123456789",
        "server": "Headway-Demo",
        "account_trade_mode": "DEMO",
        "platform": "MT5",
    }
    value.update(overrides)
    return value


def test_first_authenticated_discovery_automatically_pairs_telemetry(pairing_profile):
    item = create_terminal_discovery(pairing_profile, identity())
    binding = get_profile_broker_binding(pairing_profile)

    assert item["state"] == "APPROVED"
    assert item["auto_paired"] is True
    assert item["request_id"] == ""
    assert binding["broker"] == "HEADWAY"
    assert binding["account_id"] == "demo-123456"
    assert binding["server_name"] == "Headway-Demo"
    assert binding["terminal_id"] == "terminal-instance-123456789"
    assert binding["account_trade_mode"] == "DEMO"
    assert binding["order_submission_enabled"] is False
    assert list_pending_terminal_discoveries(pairing_profile) == []


def test_repeated_discovery_is_idempotent(pairing_profile):
    first = create_terminal_discovery(pairing_profile, identity())
    second = create_terminal_discovery(pairing_profile, identity())

    assert first["state"] == second["state"] == "APPROVED"
    assert get_profile_broker_binding(pairing_profile)["terminal_id"] == identity()["terminal_id"]
    assert list_pending_terminal_discoveries(pairing_profile) == []


def test_existing_manual_account_selection_is_completed_automatically(pairing_profile):
    bind_profile_broker(pairing_profile, "HEADWAY", "demo-123456")
    item = create_terminal_discovery(pairing_profile, identity())
    binding = get_profile_broker_binding(pairing_profile)

    assert item["state"] == "APPROVED"
    assert binding["broker"] == "HEADWAY"
    assert binding["account_id"] == "demo-123456"
    assert binding["server_name"] == "Headway-Demo"
    assert binding["terminal_id"] == identity()["terminal_id"]


def test_different_account_cannot_silently_replace_selected_account(pairing_profile):
    bind_profile_broker(
        pairing_profile, "HEADWAY", "demo-123456",
        server_name="Headway-Demo",
    )
    with pytest.raises(ValueError, match="differs from the account selected"):
        create_terminal_discovery(pairing_profile, identity(account_id="other-987654"))
    assert get_profile_broker_binding(pairing_profile)["account_id"] == "demo-123456"


def test_different_terminal_cannot_silently_replace_pinned_terminal(pairing_profile):
    create_terminal_discovery(pairing_profile, identity())
    with pytest.raises(ValueError, match="terminal differs from the terminal already paired"):
        create_terminal_discovery(
            pairing_profile,
            identity(terminal_id="another-terminal-instance-987654"),
        )
    assert get_profile_broker_binding(pairing_profile)["terminal_id"] == identity()["terminal_id"]


def test_profile_binding_tracks_mode_changes_without_replacing_live_workspace(pairing_profile):
    create_terminal_discovery(pairing_profile, identity())
    paired = create_terminal_discovery(
        pairing_profile, identity(account_trade_mode="REAL")
    )
    binding = get_profile_broker_binding(pairing_profile)
    assert paired["already_paired"] is True
    assert binding["account_id"] == "demo-123456"
    assert binding["terminal_id"] == identity()["terminal_id"]
    assert binding["account_trade_mode"] == "REAL"


def test_signal_terminal_guard_requires_exact_profile_terminal(monkeypatch):
    from app.api import live_routes

    binding = {
        "broker": "HEADWAY", "account_id": "demo-123",
        "server_name": "Headway-Demo", "terminal_id": "a" * 32,
        "account_trade_mode": "DEMO",
    }
    bridge = {
        "connected": True, "authenticated": True,
        "broker": "HEADWAY", "account_id": "demo-123",
        "server": "Headway-Demo", "terminal_id": "a" * 32,
        "account_trade_mode": "DEMO",
    }
    monkeypatch.setattr(live_routes, "get_profile_broker", lambda profile_id: binding)
    monkeypatch.setattr(live_routes, "get_bridge_status", lambda profile_id: bridge)

    live_routes._require_authenticated_profile_terminal("default", "a" * 32)

    # DEMO/REAL is live MT5 telemetry, not part of the bound terminal identity.
    bridge["account_trade_mode"] = "REAL"
    live_routes._require_authenticated_profile_terminal("default", "a" * 32)

    with pytest.raises(HTTPException) as error:
        live_routes._require_authenticated_profile_terminal("real-live", "b" * 32)
    assert error.value.status_code == 409


def test_manual_broker_binding_api_remains_disabled(pairing_profile):
    from app.api.live_routes import BrokerBindingRequest, select_profile_broker

    with pytest.raises(HTTPException) as error:
        select_profile_broker(
            pairing_profile,
            BrokerBindingRequest(
                broker="HEADWAY",
                account_id="demo-123456",
                server_name="Headway-Demo",
            ),
        )
    assert error.value.status_code == 409
    assert get_profile_broker_binding(pairing_profile)["broker"] is None


def test_discovery_route_confirms_pairing_without_enabling_orders(pairing_profile, monkeypatch):
    import asyncio
    from fastapi import Request
    from app.api import live_routes

    async def allow_signed_discovery(profile_id, request):
        return None

    monkeypatch.setattr(live_routes, "_authenticate_signal_request", allow_signed_discovery)
    request = Request({
        "type": "http",
        "method": "POST",
        "path": f"/live-api/profiles/{pairing_profile}/bridge/discovery",
        "headers": [],
    })
    payload = live_routes.TerminalDiscoveryRequest(**identity())

    result = asyncio.run(
        live_routes.discover_mt5_terminal(pairing_profile, payload, request)
    )

    assert result["state"] == "APPROVED"
    assert result["status"] == "paired"
    assert result["discovery"]["auto_paired"] is True
    assert result["order_submission_enabled"] is False
    assert list_pending_terminal_discoveries(pairing_profile) == []

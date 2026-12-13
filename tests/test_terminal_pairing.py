"""Regression coverage for approval-gated MT5 terminal discovery."""
import uuid
import pytest
from app.db.database import get_connection
from app.live.accounts import get_profile_broker_binding, initialise_broker_profile_schema
from app.live.pairing import approve_terminal_discovery, create_terminal_discovery, initialise_terminal_pairing_schema, list_pending_terminal_discoveries, reject_terminal_discovery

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
    value = {"broker":"HEADWAY","account_id":"demo-123456","terminal_id":"terminal-instance-123456789","server":"Headway-Demo","account_trade_mode":"DEMO","platform":"MT5"}
    value.update(overrides)
    return value

def test_discovery_persists_pending_without_binding(pairing_profile):
    item = create_terminal_discovery(pairing_profile, identity())
    assert item["state"] == "PENDING"
    assert len(item["request_id"]) == 48
    assert get_profile_broker_binding(pairing_profile)["broker"] is None
    assert len(list_pending_terminal_discoveries(pairing_profile)) == 1

def test_approval_binds_and_pins_terminal(pairing_profile):
    item = create_terminal_discovery(pairing_profile, identity())
    binding = approve_terminal_discovery(pairing_profile, item["request_id"])
    assert binding["broker"] == "HEADWAY"
    assert binding["server_name"] == "Headway-Demo"
    assert binding["terminal_id"] == "terminal-instance-123456789"
    assert list_pending_terminal_discoveries(pairing_profile) == []

def test_different_terminal_cannot_replace_approved_pair(pairing_profile):
    first = create_terminal_discovery(pairing_profile, identity())
    approve_terminal_discovery(pairing_profile, first["request_id"])
    second = create_terminal_discovery(pairing_profile, identity(terminal_id="another-terminal-123456789"))
    with pytest.raises(ValueError, match="different broker account or terminal"):
        approve_terminal_discovery(pairing_profile, second["request_id"])
    assert get_profile_broker_binding(pairing_profile)["terminal_id"] == "terminal-instance-123456789"

def test_rejected_discovery_cannot_be_approved(pairing_profile):
    item = create_terminal_discovery(pairing_profile, identity())
    reject_terminal_discovery(pairing_profile, item["request_id"])
    with pytest.raises(ValueError, match="missing, expired, or already decided"):
        approve_terminal_discovery(pairing_profile, item["request_id"])

def test_expired_discovery_cannot_be_approved(pairing_profile):
    item = create_terminal_discovery(pairing_profile, identity())
    with get_connection() as db:
        db.execute("UPDATE live_terminal_discoveries SET expires_at='2000-01-01T00:00:00+00:00' WHERE request_id=?", (item["request_id"],))
    with pytest.raises(ValueError, match="missing, expired, or already decided"):
        approve_terminal_discovery(pairing_profile, item["request_id"])


def test_repeated_discovery_from_approved_terminal_is_idempotent(pairing_profile):
    first = create_terminal_discovery(pairing_profile, identity())
    approve_terminal_discovery(pairing_profile, first["request_id"])
    repeated = create_terminal_discovery(pairing_profile, identity())
    assert repeated["state"] == "APPROVED"
    assert repeated["already_paired"] is True
    assert repeated["request_id"] == ""
    assert list_pending_terminal_discoveries(pairing_profile) == []


def test_manual_broker_binding_api_is_disabled(pairing_profile):
    from fastapi import HTTPException
    from app.api.live_routes import BrokerBindingRequest, select_profile_broker

    with pytest.raises(HTTPException) as error:
        select_profile_broker(
            pairing_profile,
            BrokerBindingRequest(
                broker="HEADWAY", account_id="demo-123456",
                server_name="Headway-Demo",
            ),
        )
    assert error.value.status_code == 409
    assert get_profile_broker_binding(pairing_profile)["broker"] is None


def test_legacy_account_binding_is_upgraded_only_after_discovery_approval(pairing_profile):
    from app.live.accounts import bind_profile_broker

    bind_profile_broker(pairing_profile, "HEADWAY", "demo-123456")
    pending = create_terminal_discovery(pairing_profile, identity())
    assert pending["state"] == "PENDING"
    before = get_profile_broker_binding(pairing_profile)
    assert before["terminal_id"] is None
    assert before["server_name"] is None

    approved = approve_terminal_discovery(pairing_profile, pending["request_id"])
    assert approved["broker"] == "HEADWAY"
    assert approved["account_id"] == "demo-123456"
    assert approved["server_name"] == "Headway-Demo"
    assert approved["terminal_id"] == "terminal-instance-123456789"


def test_discovery_route_exposes_top_level_state_expected_by_mql5(pairing_profile, monkeypatch):
    import asyncio
    from fastapi import Request
    from app.api import live_routes

    async def allow_signed_discovery(profile_id, request):
        return None

    monkeypatch.setattr(live_routes, "_authenticate_signal_request", allow_signed_discovery)
    request = Request({
        "type": "http", "method": "POST",
        "path": f"/live-api/profiles/{pairing_profile}/bridge/discovery",
        "headers": [],
    })
    payload = live_routes.TerminalDiscoveryRequest(**identity())

    pending = asyncio.run(live_routes.discover_mt5_terminal(pairing_profile, payload, request))
    assert pending["state"] == "PENDING"
    assert pending["discovery"]["state"] == "PENDING"
    assert pending["order_submission_enabled"] is False

    approve_terminal_discovery(pairing_profile, pending["discovery"]["request_id"])
    approved = asyncio.run(live_routes.discover_mt5_terminal(pairing_profile, payload, request))
    assert approved["state"] == "APPROVED"
    assert approved["status"] == "paired"

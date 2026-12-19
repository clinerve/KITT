import asyncio
import time

import pytest
from pydantic import ValidationError
from fastapi import HTTPException
from starlette.requests import Request

from app.api import live_routes
from app.live.bridge import sign_bridge_message

SECRET = "mql5-signal-route-test-secret-at-least-32-bytes"


def signed_request(path, body):
    timestamp = str(int(time.time()))
    nonce = "signal-route-" + str(time.time_ns())
    signature = sign_bridge_message(
        SECRET, timestamp, nonce, "POST", path, body,
    )
    headers = [
        (b"content-type", b"application/json"),
        (b"x-kitt-timestamp", timestamp.encode()),
        (b"x-kitt-nonce", nonce.encode()),
        (b"x-kitt-signature", signature.encode()),
    ]
    delivered = False

    async def receive():
        nonlocal delivered
        if delivered:
            return {"type": "http.request", "body": b"", "more_body": False}
        delivered = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request({
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": headers,
        "server": ("testserver", 80),
        "client": ("127.0.0.1", 12345),
    }, receive)


def test_mql5_signal_poll_route_requires_signed_exact_body(monkeypatch):
    path = "/live-api/profiles/profile-a/bridge/signals/poll"
    body = b'{"limit":1,"terminal_id":"terminal-instance-123456789"}'
    monkeypatch.setattr(live_routes.settings, "LIVE_BRIDGE_SHARED_SECRET", SECRET)
    monkeypatch.setattr(live_routes, "consume_bridge_nonce", lambda nonce: None)
    monkeypatch.setattr(live_routes, "get_profile_broker", lambda profile_id: {
        "broker": "HEADWAY", "account_id": "demo-123", "server_name": "Headway-Demo",
        "terminal_id": "terminal-instance-123456789", "account_trade_mode": "DEMO",
    })
    monkeypatch.setattr(live_routes, "get_bridge_status", lambda profile_id: {
        "connected": True, "authenticated": True, "broker": "HEADWAY",
        "account_id": "demo-123", "server": "Headway-Demo",
        "terminal_id": "terminal-instance-123456789", "account_trade_mode": "DEMO",
    })
    monkeypatch.setattr(
        live_routes, "poll_signals",
        lambda profile_id, limit: {
            "status": "success", "profile_id": profile_id, "count": limit,
            "signals": [], "order_submission_enabled": False,
        },
    )
    result = asyncio.run(live_routes.poll_bridge_signals(
        "profile-a", live_routes.SignalPollRequest(limit=1, terminal_id="terminal-instance-123456789"), signed_request(path, body),
    ))
    assert result["status"] == "success"
    assert result["order_submission_enabled"] is False


def test_mql5_signal_poll_route_rejects_tampered_body(monkeypatch):
    path = "/live-api/profiles/profile-a/bridge/signals/poll"
    monkeypatch.setattr(live_routes.settings, "LIVE_BRIDGE_SHARED_SECRET", SECRET)
    monkeypatch.setattr(live_routes, "consume_bridge_nonce", lambda nonce: None)
    monkeypatch.setattr(
        live_routes, "poll_signals",
        lambda *args, **kwargs: pytest.fail("Tampered signal poll must not reach the service."),
    )
    timestamp = str(int(time.time()))
    nonce = "signal-route-tamper-" + str(time.time_ns())
    signature = sign_bridge_message(SECRET, timestamp, nonce, "POST", path, b'{"limit":1,"terminal_id":"terminal-instance-123456789"}')
    body = b'{"limit":2,"terminal_id":"terminal-instance-123456789"}'

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    request = Request({
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": "POST", "scheme": "http", "path": path, "raw_path": path.encode(),
        "query_string": b"", "server": ("testserver", 80), "client": ("127.0.0.1", 12345),
        "headers": [
            (b"content-type", b"application/json"),
            (b"x-kitt-timestamp", timestamp.encode()),
            (b"x-kitt-nonce", nonce.encode()),
            (b"x-kitt-signature", signature.encode()),
        ],
    }, receive)
    with pytest.raises(HTTPException) as error:
        asyncio.run(live_routes.poll_bridge_signals(
            "profile-a", live_routes.SignalPollRequest(limit=2, terminal_id="terminal-instance-123456789"), request,
        ))
    assert error.value.status_code == 401


def test_mql5_signal_ack_route_requires_matching_authenticated_account(monkeypatch):
    path = "/live-api/profiles/profile-a/bridge/signals/ack"
    body = b'{"signal_id":"signal-1","terminal_id":"terminal-instance-123456789","outcome":"RECEIVED","reason":""}'
    monkeypatch.setattr(live_routes.settings, "LIVE_BRIDGE_SHARED_SECRET", SECRET)
    monkeypatch.setattr(live_routes, "consume_bridge_nonce", lambda nonce: None)
    monkeypatch.setattr(
        live_routes, "get_profile_broker",
        lambda profile_id: {
            "broker": "HEADWAY", "account_id": "demo-123",
            "server_name": "Headway-Demo", "terminal_id": "terminal-instance-123456789",
            "account_trade_mode": "DEMO",
        },
    )
    monkeypatch.setattr(
        live_routes, "get_bridge_status",
        lambda profile_id: {
            "connected": True, "authenticated": True,
            "broker": "HEADWAY", "account_id": "demo-123",
            "server": "Headway-Demo", "terminal_id": "terminal-instance-123456789",
            "account_trade_mode": "DEMO",
        },
    )
    monkeypatch.setattr(
        live_routes, "acknowledge_signal",
        lambda profile_id, signal_id, outcome, reason: {
            "signal_id": signal_id, "state": "ACKNOWLEDGED", "idempotent": False,
        },
    )
    result = asyncio.run(live_routes.acknowledge_bridge_signal(
        "profile-a",
        live_routes.SignalAcknowledgementRequest(
            signal_id="signal-1", terminal_id="terminal-instance-123456789", outcome="RECEIVED", reason="",
        ),
        signed_request(path, body),
    ))
    assert result["status"] == "accepted"
    assert result["order_submission_enabled"] is False


def test_demo_execution_poll_route_is_signed_and_terminal_bound(monkeypatch):
    path = "/live-api/profiles/profile-a/bridge/execution/poll"
    body = b'{"terminal_id":"terminal-instance-123456789","limit":1}'
    monkeypatch.setattr(live_routes.settings, "LIVE_BRIDGE_SHARED_SECRET", SECRET)
    monkeypatch.setattr(live_routes, "consume_bridge_nonce", lambda nonce: None)
    monkeypatch.setattr(
        live_routes, "poll_demo_execution_commands",
        lambda profile_id, terminal_id, limit: {
            "status": "success", "commands": [], "count": 0,
            "demo_order_submission_enabled": True, "live_order_submission_enabled": False,
            "received_terminal_id": terminal_id,
        },
    )
    result = asyncio.run(live_routes.poll_demo_execution(
        "profile-a",
        live_routes.ExecutionCommandPollRequest(terminal_id="terminal-instance-123456789", limit=1),
        signed_request(path, body),
    ))
    assert result["received_terminal_id"] == "terminal-instance-123456789"
    assert result["command_delivery_enabled"] is True
    assert result["demo_order_submission_enabled"] is True
    assert result["live_order_submission_enabled"] is False


def test_demo_execution_ack_route_requires_signed_terminal_identity(monkeypatch):
    path = "/live-api/profiles/profile-a/bridge/execution/ack"
    monkeypatch.setattr(live_routes, "get_bridge_status", lambda profile_id: {"account_trade_mode":"DEMO"})
    monkeypatch.setattr(live_routes, "read_live_quick_execution_permission", lambda profile_id: {"armed":False})
    body = b'{"command_id":"command-a","terminal_id":"terminal-instance-123456789","outcome":"UNKNOWN","reason":"uncertain"}'
    monkeypatch.setattr(live_routes.settings, "LIVE_BRIDGE_SHARED_SECRET", SECRET)
    monkeypatch.setattr(live_routes, "consume_bridge_nonce", lambda nonce: None)
    monkeypatch.setattr(
        live_routes, "acknowledge_demo_execution_command",
        lambda profile_id, command_id, terminal_id, **kwargs: {
            "command_id": command_id, "state": kwargs["outcome"],
            "terminal_id": terminal_id, "idempotent": False,
        },
    )
    result = asyncio.run(live_routes.acknowledge_demo_execution(
        "profile-a",
        live_routes.ExecutionCommandAcknowledgementRequest(
            command_id="command-a", terminal_id="terminal-instance-123456789",
            outcome="UNKNOWN", reason="uncertain",
        ),
        signed_request(path, body),
    ))
    assert result["terminal_id"] == "terminal-instance-123456789"
    assert result["demo_order_submission_enabled"] is True
    assert result["live_order_submission_enabled"] is False


def test_demo_position_management_route_requires_signed_request(monkeypatch):
    path = "/live-api/profiles/profile-a/bridge/positions/manage"
    monkeypatch.setattr(live_routes, "get_bridge_status", lambda profile_id: {"account_trade_mode":"DEMO"})
    monkeypatch.setattr(live_routes, "read_live_quick_execution_permission", lambda profile_id: {"armed":False})
    body = b'{"action":"MODIFY","position_ticket":"90001","stop_loss":1.1005}'
    monkeypatch.setattr(live_routes.settings, "LIVE_BRIDGE_SHARED_SECRET", SECRET)
    monkeypatch.setattr(live_routes, "consume_bridge_nonce", lambda nonce: None)
    monkeypatch.setattr(
        live_routes, "queue_demo_position_management",
        lambda profile_id, **kwargs: {
            "command_id": "command-management", "command_type": kwargs["action"],
            "position_ticket": kwargs["position_ticket"], "state": "QUEUED",
        },
    )
    result = asyncio.run(live_routes.manage_demo_position(
        "profile-a",
        live_routes.PositionManagementRequest(
            action="MODIFY", position_ticket="90001", stop_loss=1.1005,
        ),
        signed_request(path, body),
    ))
    assert result["demo_only"] is True
    assert result["command_type"] == "MODIFY"
    assert result["state"] == "QUEUED"


def test_live_quick_permission_endpoint_requires_explicit_risk_confirmation(monkeypatch):
    captured={}
    monkeypatch.setattr(
        live_routes,"arm_live_quick_execution",
        lambda profile_id,**kwargs: captured.update({"profile_id":profile_id,**kwargs}) or {
            "profile_id":profile_id,"armed":True,"risk_percent":kwargs["risk_percent"],
        },
    )
    with pytest.raises(HTTPException) as error:
        live_routes.set_quick_execution_permission(
            "profile-a",
            live_routes.LiveQuickExecutionArmRequest(confirm_live_risk=False,risk_percent=0.10),
        )
    assert error.value.status_code==409
    result=live_routes.set_quick_execution_permission(
        "profile-a",
        live_routes.LiveQuickExecutionArmRequest(confirm_live_risk=True,risk_percent=0.10),
    )
    assert captured["profile_id"]=="profile-a"
    assert captured["armed"] is True
    assert result["permission"]["risk_percent"]==pytest.approx(0.10)


def test_live_quick_permission_endpoint_enforces_hard_risk_cap():
    with pytest.raises(ValidationError):
        live_routes.LiveQuickExecutionArmRequest(confirm_live_risk=True,risk_percent=0.26)

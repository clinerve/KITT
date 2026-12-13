import time

from app.core import dashboard_auth


def test_dashboard_session_is_signed_and_csrf_bound(monkeypatch):
    monkeypatch.setattr(dashboard_auth.settings, "DASHBOARD_USERNAME", "operator")
    monkeypatch.setattr(dashboard_auth.settings, "DASHBOARD_PASSWORD", "long-test-password-123")
    monkeypatch.setattr(dashboard_auth.settings, "DASHBOARD_SESSION_SECRET", "s" * 48)
    monkeypatch.setattr(dashboard_auth.settings, "DASHBOARD_SESSION_TTL_SECONDS", 3600)

    token, csrf, ttl = dashboard_auth.create_dashboard_session()
    session = dashboard_auth.read_dashboard_session(token)

    assert ttl == 3600
    assert session is not None
    assert dashboard_auth.validate_csrf(session, csrf)
    assert not dashboard_auth.validate_csrf(session, "wrong-token")
    assert dashboard_auth.read_dashboard_session(token + "tampered") is None


def test_dashboard_auth_requires_strong_server_configuration(monkeypatch):
    monkeypatch.setattr(dashboard_auth.settings, "DASHBOARD_USERNAME", "operator")
    monkeypatch.setattr(dashboard_auth.settings, "DASHBOARD_PASSWORD", "short")
    monkeypatch.setattr(dashboard_auth.settings, "DASHBOARD_SESSION_SECRET", "tiny")
    assert not dashboard_auth.dashboard_auth_configured()


def test_dashboard_credentials_and_failure_throttle(monkeypatch):
    monkeypatch.setattr(dashboard_auth.settings, "DASHBOARD_USERNAME", "operator")
    monkeypatch.setattr(dashboard_auth.settings, "DASHBOARD_PASSWORD", "long-test-password-123")
    monkeypatch.setattr(dashboard_auth.settings, "DASHBOARD_SESSION_SECRET", "s" * 48)
    dashboard_auth._login_failures.clear()

    assert dashboard_auth.authenticate_dashboard_user(
        "operator", "long-test-password-123", "127.0.0.1"
    )
    for _ in range(dashboard_auth._LOGIN_MAX_FAILURES):
        assert not dashboard_auth.authenticate_dashboard_user(
            "operator", "incorrect-password", "192.0.2.10"
        )
    assert not dashboard_auth.authenticate_dashboard_user(
        "operator", "long-test-password-123", "192.0.2.10"
    )


def test_only_hmac_verified_mt5_post_routes_bypass_browser_sessions():
    signed = "/live-api/profiles/default/bridge/heartbeat"
    assert dashboard_auth.is_signed_mt5_request(signed, "POST")
    assert dashboard_auth.is_signed_mt5_request(
        "/live-api/profiles/default/bridge/discovery", "POST"
    )
    assert not dashboard_auth.is_signed_mt5_request(signed, "GET")
    assert not dashboard_auth.is_signed_mt5_request(
        "/live-api/profiles/default/bridge/status", "GET"
    )
    assert not dashboard_auth.is_signed_mt5_request(
        "/live-api/profiles/default/bridge/discovery/pending", "GET"
    )

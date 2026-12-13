"""Single-user dashboard authentication and signed browser sessions.

The MT5 EA uses its independent request-signature protocol; browser sessions
never replace or weaken bridge HMAC authentication.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import secrets
import threading
import time
from typing import Any

from app.core.config import settings

SESSION_COOKIE_NAME = "kitt_session"
DEFAULT_SESSION_TTL_SECONDS = 12 * 60 * 60
_LOGIN_WINDOW_SECONDS = 15 * 60
_LOGIN_MAX_FAILURES = 5
_login_failures: dict[str, list[float]] = {}
_login_lock = threading.Lock()


def dashboard_auth_configured() -> bool:
    return bool(
        settings.DASHBOARD_USERNAME
        and settings.DASHBOARD_PASSWORD
        and len(settings.DASHBOARD_PASSWORD) >= 14
        and len(settings.DASHBOARD_SESSION_SECRET.encode("utf-8")) >= 32
    )


def authenticate_dashboard_user(username: str, password: str, client_ip: str) -> bool:
    if not dashboard_auth_configured():
        return False
    now = time.time()
    key = client_ip or "unknown"
    with _login_lock:
        failures = [stamp for stamp in _login_failures.get(key, []) if now - stamp < _LOGIN_WINDOW_SECONDS]
        _login_failures[key] = failures
        if len(failures) >= _LOGIN_MAX_FAILURES:
            return False

    username_ok = hmac.compare_digest(str(username), settings.DASHBOARD_USERNAME)
    password_ok = hmac.compare_digest(str(password), settings.DASHBOARD_PASSWORD)
    if username_ok and password_ok:
        with _login_lock:
            _login_failures.pop(key, None)
        return True

    with _login_lock:
        _login_failures.setdefault(key, []).append(now)
    return False


def _sign(payload: str) -> str:
    return hmac.new(
        settings.DASHBOARD_SESSION_SECRET.encode("utf-8"),
        payload.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()


def create_dashboard_session() -> tuple[str, str, int]:
    ttl = max(300, min(int(settings.DASHBOARD_SESSION_TTL_SECONDS), 7 * 24 * 60 * 60))
    csrf_token = secrets.token_urlsafe(32)
    payload = {
        "exp": int(time.time()) + ttl,
        "csrf": csrf_token,
        "nonce": secrets.token_urlsafe(24),
    }
    encoded = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ).decode("ascii").rstrip("=")
    return f"{encoded}.{_sign(encoded)}", csrf_token, ttl


def read_dashboard_session(token: str | None) -> dict[str, Any] | None:
    if not token or not dashboard_auth_configured():
        return None
    try:
        encoded, signature = token.split(".", 1)
        if not hmac.compare_digest(_sign(encoded), signature):
            return None
        padded = encoded + "=" * (-len(encoded) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        if not isinstance(payload, dict):
            return None
        if int(payload.get("exp", 0)) <= int(time.time()):
            return None
        if not isinstance(payload.get("csrf"), str) or not payload["csrf"]:
            return None
        if not isinstance(payload.get("nonce"), str) or not payload["nonce"]:
            return None
        return payload
    except (ValueError, TypeError, KeyError, json.JSONDecodeError, binascii.Error):
        return None


def validate_csrf(session: dict[str, Any], supplied_token: str | None) -> bool:
    expected = session.get("csrf", "")
    return bool(
        supplied_token
        and isinstance(expected, str)
        and hmac.compare_digest(expected, supplied_token)
    )

def is_signed_mt5_request(path: str, method: str) -> bool:
    """Identify only EA routes that independently verify bridge HMAC + nonce."""
    signed_suffixes = (
        "/bridge/discovery",
        "/bridge/heartbeat",
        "/bridge/signals/poll",
        "/bridge/signals/ack",
        "/bridge/positions/manage",
        "/bridge/execution/poll",
        "/bridge/execution/ack",
    )
    return (
        method.upper() == "POST"
        and path.startswith("/live-api/profiles/")
        and any(path.endswith(suffix) for suffix in signed_suffixes)
    )

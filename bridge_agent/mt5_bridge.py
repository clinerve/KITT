"""Read-only MT5 telemetry agent for KITT.

This agent never submits, modifies, or closes an order. It reports the currently
logged-in terminal/account identity and health to KITT using signed heartbeats.
Run only on a trusted Windows machine with the MetaTrader 5 desktop terminal.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any

import MetaTrader5 as mt5


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Required environment variable is missing: {name}")
    return value


def _signature(secret: str, timestamp: str, nonce: str, method: str, path: str, body: bytes) -> str:
    import hashlib
    import hmac

    canonical = (
        timestamp.encode("ascii") + b"\n"
        + nonce.encode("ascii") + b"\n"
        + method.upper().encode("ascii") + b"\n"
        + path.encode("utf-8") + b"\n" + body
    )
    return hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()


def _validate_api_url(base_url: str) -> None:
    parsed = urllib.parse.urlparse(base_url)
    if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1"}:
        raise RuntimeError("KITT_API_URL must use HTTPS (HTTP is allowed only for localhost).")
    if parsed.scheme not in {"https", "http"} or not parsed.netloc:
        raise RuntimeError("KITT_API_URL must be an absolute HTTP(S) URL.")


def _account_payload(expected_broker: str, expected_account: str, expected_server: str) -> dict[str, Any]:
    terminal = mt5.terminal_info()
    account = mt5.account_info()
    terminal_connected = bool(terminal and getattr(terminal, "connected", False))
    actual_login = str(account.login) if account is not None else ""
    actual_server = str(account.server).strip() if account is not None else ""
    identity_matches = (
        account is not None
        and actual_login == expected_account
        and actual_server.casefold() == expected_server.casefold()
        and terminal_connected
    )
    return {
        "broker": expected_broker,
        "account_id": expected_account,
        "terminal_connected": terminal_connected,
        "authenticated": bool(identity_matches),
        "trading_allowed": bool(
            identity_matches
            and getattr(account, "trade_allowed", False)
            and getattr(account, "trade_expert", False)
        ),
        "account_currency": str(account.currency) if identity_matches else None,
        "balance": float(account.balance) if identity_matches else None,
        "equity": float(account.equity) if identity_matches else None,
        "server": actual_server or None,
        "platform": "MT5",
    }


def send_heartbeat(
    api_url: str,
    profile_id: str,
    secret: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    path = f"/live-api/profiles/{urllib.parse.quote(profile_id, safe='')}/bridge/heartbeat"
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True, allow_nan=False).encode("utf-8")
    timestamp = str(int(time.time()))
    nonce = secrets.token_urlsafe(24)
    signature = _signature(secret, timestamp, nonce, "POST", path, body)
    request = urllib.request.Request(
        api_url.rstrip("/") + path,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-KITT-Timestamp": timestamp,
            "X-KITT-Nonce": nonce,
            "X-KITT-Signature": signature,
        },
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description="KITT read-only MetaTrader 5 bridge")
    parser.add_argument("--once", action="store_true", help="send one heartbeat and exit")
    args = parser.parse_args()

    api_url = _required("KITT_API_URL").rstrip("/")
    profile_id = _required("KITT_PROFILE_ID")
    secret = _required("KITT_BRIDGE_SHARED_SECRET")
    broker = _required("KITT_BROKER").upper()
    account_id = _required("KITT_ACCOUNT_ID")
    server = _required("KITT_SERVER_NAME")
    terminal_path = os.getenv("MT5_TERMINAL_PATH", "").strip()
    if len(secret) < 32:
        raise RuntimeError("KITT_BRIDGE_SHARED_SECRET must contain at least 32 characters.")
    if broker not in {"EXNESS", "HEADWAY"}:
        raise RuntimeError("KITT_BROKER must be EXNESS or HEADWAY.")
    _validate_api_url(api_url)

    initialized = mt5.initialize(path=terminal_path) if terminal_path else mt5.initialize()
    if not initialized:
        print(f"MT5 terminal initialization failed: {mt5.last_error()}")
    else:
        print("MT5 terminal initialized; read-only telemetry mode active.")

    try:
        while True:
            if not initialized:
                initialized = mt5.initialize(path=terminal_path) if terminal_path else mt5.initialize()
            payload = _account_payload(broker, account_id, server) if initialized else {
                "broker": broker,
                "account_id": account_id,
                "terminal_connected": False,
                "authenticated": False,
                "trading_allowed": False,
                "platform": "MT5",
            }
            try:
                result = send_heartbeat(api_url, profile_id, secret, payload)
                bridge = result.get("bridge", {})
                state = bridge.get("status", "UNKNOWN")
                print(f"{datetime.now(timezone.utc).isoformat()} bridge={state} "
                      f"authenticated={bridge.get('authenticated', False)} "
                      f"trading_allowed={bridge.get('trading_allowed', False)}")
            except (urllib.error.URLError, TimeoutError, ValueError) as error:
                print(f"Heartbeat delivery failed: {error}")

            if args.once:
                break
            time.sleep(15)
    finally:
        if initialized:
            mt5.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

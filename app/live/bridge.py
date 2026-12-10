"""Authenticated heartbeat boundary for a local broker execution bridge."""
from __future__ import annotations
import hashlib
import hmac
import math
import re
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any
from app.db.database import get_connection
from app.live.accounts import get_profile_broker

NONCE_PATTERN = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
MAX_CLOCK_SKEW_SECONDS = 60
HEARTBEAT_TTL_SECONDS = 90

class BridgeAuthenticationError(RuntimeError):
    """Raised when a bridge request cannot be authenticated safely."""

def canonical_bridge_message(timestamp: str, nonce: str, method: str, path: str, body: bytes) -> bytes:
    return (timestamp.encode("ascii") + b"\n" + nonce.encode("ascii") + b"\n" + method.upper().encode("ascii") + b"\n" + path.encode("utf-8") + b"\n" + body)

def sign_bridge_message(secret: str, timestamp: str, nonce: str, method: str, path: str, body: bytes) -> str:
    if not secret or len(secret) < 32:
        raise BridgeAuthenticationError("Bridge shared secret must be at least 32 characters.")
    return hmac.new(secret.encode("utf-8"), canonical_bridge_message(timestamp, nonce, method, path, body), hashlib.sha256).hexdigest()

def verify_bridge_signature(secret: str, timestamp: str, nonce: str, method: str, path: str, body: bytes, signature: str, *, now: float | None = None) -> None:
    if not secret or len(secret) < 32:
        raise BridgeAuthenticationError("LIVE bridge authentication is not configured.")
    if not timestamp.isdigit() or not NONCE_PATTERN.fullmatch(nonce or ""):
        raise BridgeAuthenticationError("Bridge timestamp or nonce is malformed.")
    current_time = time.time() if now is None else now
    if abs(current_time - int(timestamp)) > MAX_CLOCK_SKEW_SECONDS:
        raise BridgeAuthenticationError("Bridge request timestamp is outside the allowed clock window.")
    expected = sign_bridge_message(secret, timestamp, nonce, method, path, body)
    if not hmac.compare_digest(expected, (signature or "").lower()):
        raise BridgeAuthenticationError("Bridge request signature is invalid.")

def consume_bridge_nonce(nonce: str) -> None:
    try:
        with get_connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS live_bridge_nonces (
                nonce TEXT PRIMARY KEY, created_at TEXT NOT NULL)""")
            db.execute("DELETE FROM live_bridge_nonces WHERE julianday(created_at) < julianday('now', '-10 minutes')")
            db.execute("INSERT INTO live_bridge_nonces (nonce, created_at) VALUES (?, ?)",
                       (nonce, datetime.now(timezone.utc).isoformat()))
    except sqlite3.IntegrityError as error:
        raise BridgeAuthenticationError("Bridge nonce has already been used.") from error

def initialise_live_bridge_schema() -> None:
    with get_connection() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS live_bridge_heartbeats (
            profile_id TEXT PRIMARY KEY,
            broker TEXT NOT NULL CHECK (broker IN ('EXNESS', 'HEADWAY')),
            account_id TEXT NOT NULL,
            terminal_connected INTEGER NOT NULL,
            authenticated INTEGER NOT NULL,
            trading_allowed INTEGER NOT NULL,
            account_currency TEXT,
            balance REAL,
            equity REAL,
            server TEXT,
            platform TEXT NOT NULL DEFAULT 'MT5',
            last_seen_at TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS live_bridge_nonces (
            nonce TEXT PRIMARY KEY, created_at TEXT NOT NULL)""")

def record_bridge_heartbeat(profile_id: str, payload: Any) -> dict[str, Any]:
    binding = get_profile_broker(profile_id)
    if not binding.get("broker") or not binding.get("account_id"):
        raise ValueError("Select one broker account for this profile before pairing a bridge.")
    if payload.broker != binding["broker"] or payload.account_id != binding["account_id"]:
        raise ValueError("Bridge broker/account identity does not match this profile's selected account.")
    if payload.broker not in {"EXNESS", "HEADWAY"}:
        raise ValueError("Bridge broker must be EXNESS or HEADWAY.")
    for field in ("balance", "equity"):
        value = getattr(payload, field)
        if value is not None and (not math.isfinite(value) or value < 0):
            raise ValueError(f"Bridge {field} must be a finite non-negative number.")
    seen_at = datetime.now(timezone.utc).isoformat()
    with get_connection() as db:
        db.execute("""INSERT INTO live_bridge_heartbeats (
            profile_id, broker, account_id, terminal_connected, authenticated,
            trading_allowed, account_currency, balance, equity, server, platform, last_seen_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(profile_id) DO UPDATE SET
            broker=excluded.broker, account_id=excluded.account_id,
            terminal_connected=excluded.terminal_connected, authenticated=excluded.authenticated,
            trading_allowed=excluded.trading_allowed, account_currency=excluded.account_currency,
            balance=excluded.balance, equity=excluded.equity, server=excluded.server,
            platform=excluded.platform, last_seen_at=excluded.last_seen_at""",
            (profile_id, payload.broker, payload.account_id, int(payload.terminal_connected),
             int(payload.authenticated), int(payload.trading_allowed), payload.account_currency,
             payload.balance, payload.equity, payload.server, payload.platform, seen_at))
    return get_bridge_status(profile_id)

def get_bridge_status(profile_id: str) -> dict[str, Any]:
    with get_connection() as db:
        row = db.execute("SELECT * FROM live_bridge_heartbeats WHERE profile_id = ?", (profile_id,)).fetchone()
    if row is None:
        return {"profile_id": profile_id, "status": "NOT_PAIRED", "connected": False,
                "authenticated": False, "trading_allowed": False,
                "order_submission_enabled": False,
                "blocked_reason": "No authenticated bridge heartbeat has been received."}
    result = dict(row)
    binding = get_profile_broker(profile_id)
    identity_matches = (binding.get("broker") == result["broker"] and binding.get("account_id") == result["account_id"])
    last_seen = datetime.fromisoformat(result["last_seen_at"])
    age = max(0.0, (datetime.now(timezone.utc) - last_seen).total_seconds())
    fresh = age <= HEARTBEAT_TTL_SECONDS
    connected = bool(result["terminal_connected"]) and bool(result["authenticated"]) and fresh and identity_matches
    result.update(status="CONNECTED" if connected else "STALE_OR_DISCONNECTED",
                  connected=connected, authenticated=bool(result["authenticated"]) and fresh,
                  trading_allowed=bool(result["trading_allowed"]) and connected,
                  heartbeat_age_seconds=round(age, 2), order_submission_enabled=False)
    result["blocked_reason"] = ("Profile broker/account selection changed; pair the matching bridge again."
                                if not identity_matches else
                                "Bridge heartbeat is stale; LIVE operations remain disabled."
                                if not fresh else
                                "Bridge pairing is telemetry-only; LIVE order submission is not implemented.")
    if not identity_matches:
        result["status"] = "PROFILE_BINDING_MISMATCH"
        result["authenticated"] = False
        result["trading_allowed"] = False
    return result

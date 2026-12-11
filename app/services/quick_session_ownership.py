"""Persisted Quick Trading session ownership tags for read-only MT5 reconciliation."""
from __future__ import annotations

import hashlib
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any

from app.db.database import get_connection
from app.live.accounts import get_profile_broker
from app.live.bridge import get_bridge_status
from app.services.quick_trading import get_quick_session

MAX_MT5_MAGIC = 2_147_483_647


def initialise_quick_ownership_schema() -> None:
    with get_connection() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS quick_session_execution_ownership (
                session_id TEXT PRIMARY KEY,
                profile_id TEXT NOT NULL,
                broker TEXT NOT NULL CHECK (broker IN ('EXNESS', 'HEADWAY')),
                broker_account_id TEXT NOT NULL,
                server_name TEXT NOT NULL,
                magic_number INTEGER NOT NULL CHECK (magic_number BETWEEN 1 AND 2147483647),
                comment_tag TEXT NOT NULL CHECK (length(comment_tag) BETWEEN 4 AND 16),
                created_at TEXT NOT NULL,
                UNIQUE (profile_id, broker, broker_account_id, magic_number),
                UNIQUE (profile_id, broker, broker_account_id, comment_tag)
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_quick_ownership_account
            ON quick_session_execution_ownership(profile_id, broker, broker_account_id)
        """)


def _resolve_identity(session_id: str, profile_id: str) -> dict[str, str]:
    session = get_quick_session(session_id)
    if session is None:
        raise ValueError("Quick Trading session was not found.")
    if session.get("status") != "RUNNING":
        raise ValueError("Only a RUNNING Quick Trading session can be bound to a broker account.")
    binding = get_profile_broker(profile_id)
    broker = str(binding.get("broker") or "").upper()
    account_id = str(binding.get("account_id") or "")
    server = str(binding.get("server_name") or "").strip()
    if broker not in {"EXNESS", "HEADWAY"} or not account_id or not server:
        raise ValueError("A complete broker, account ID and MT5 server binding is required.")
    bridge = get_bridge_status(profile_id)
    if bridge.get("connected") is not True or bridge.get("authenticated") is not True:
        raise ValueError("A fresh authenticated MT5 bridge is required before session ownership can be bound.")
    if bridge.get("broker") != broker or str(bridge.get("account_id") or "") != account_id:
        raise ValueError("Bridge identity does not match the selected broker account.")
    if str(bridge.get("server") or "").casefold() != server.casefold():
        raise ValueError("Bridge server does not match the selected broker account.")
    return {
        "profile_id": profile_id, "broker": broker,
        "broker_account_id": account_id, "server_name": server,
    }


def bind_quick_session_ownership(
    session_id: str, profile_id: str, *, now: datetime | None = None
) -> dict[str, Any]:
    """Create one immutable broker/account identity; this does not enable execution."""
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("A Quick Trading session ID is required.")
    if not isinstance(profile_id, str) or not profile_id.strip():
        raise ValueError("A broker profile ID is required.")
    identity = _resolve_identity(session_id, profile_id)
    digest = hashlib.sha256(f"{session_id}:{profile_id}".encode()).hexdigest()
    magic_number = (int(digest[:8], 16) % MAX_MT5_MAGIC) + 1
    try:
        tag = f"KQ{uuid.UUID(session_id).hex[:10].upper()}"
    except (ValueError, AttributeError):
        tag = f"KQ{digest[:10].upper()}"
    timestamp = now or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        raise ValueError("Ownership timestamps must include a timezone.")
    created_at = timestamp.astimezone(timezone.utc).isoformat()
    initialise_quick_ownership_schema()
    with get_connection() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT * FROM quick_session_execution_ownership WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        if existing is not None:
            result = dict(existing)
            if any(result[key] != value for key, value in identity.items()):
                raise ValueError("A Quick Trading session cannot be rebound to another broker account.")
            return result
        try:
            db.execute("""
                INSERT INTO quick_session_execution_ownership (
                    session_id, profile_id, broker, broker_account_id, server_name,
                    magic_number, comment_tag, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (session_id, identity["profile_id"], identity["broker"],
                  identity["broker_account_id"], identity["server_name"],
                  magic_number, tag, created_at))
        except sqlite3.IntegrityError as error:
            raise ValueError("The generated session ownership identity conflicts with an existing session.") from error
        row = db.execute(
            "SELECT * FROM quick_session_execution_ownership WHERE session_id = ?",
            (session_id,),
        ).fetchone()
    return dict(row)


def get_quick_session_ownership(session_id: str) -> dict[str, Any] | None:
    initialise_quick_ownership_schema()
    with get_connection() as db:
        row = db.execute(
            "SELECT * FROM quick_session_execution_ownership WHERE session_id = ?",
            (session_id,),
        ).fetchone()
    return dict(row) if row is not None else None


def identify_session_positions(session_id: str, bridge_snapshot: dict[str, Any]) -> dict[str, Any]:
    """Identify positions only when account, magic number and comment tag all match."""
    ownership = get_quick_session_ownership(session_id)
    if ownership is None:
        raise ValueError("Quick Trading session has no persisted broker ownership identity.")
    if not isinstance(bridge_snapshot, dict):
        raise ValueError("A broker bridge snapshot is required.")
    if bridge_snapshot.get("connected") is not True or bridge_snapshot.get("authenticated") is not True:
        raise ValueError("Fresh authenticated bridge telemetry is required for position reconciliation.")
    for field, snapshot_field in (
        ("profile_id", "profile_id"), ("broker", "broker"),
        ("broker_account_id", "account_id"),
    ):
        if str(bridge_snapshot.get(snapshot_field) or "") != str(ownership[field]):
            raise ValueError("Bridge profile or broker account does not match this session's ownership binding.")
    if str(bridge_snapshot.get("server") or "").casefold() != ownership["server_name"].casefold():
        raise ValueError("Bridge server does not match this session's ownership binding.")
    positions = bridge_snapshot.get("positions")
    if not isinstance(positions, list):
        raise ValueError("Bridge position snapshot is malformed.")
    owned: list[dict[str, Any]] = []
    ambiguous = 0
    seen: set[str] = set()
    for position in positions:
        if not isinstance(position, dict):
            raise ValueError("Bridge position snapshot contains a malformed position.")
        ticket = str(position.get("ticket") or "")
        if not ticket or ticket in seen:
            raise ValueError("Bridge position snapshot contains a missing or duplicate ticket.")
        seen.add(ticket)
        magic_match = position.get("magic") == ownership["magic_number"]
        comment_match = position.get("comment") == ownership["comment_tag"]
        if magic_match and comment_match:
            owned.append(position)
        elif magic_match or comment_match:
            ambiguous += 1
    if ambiguous:
        raise ValueError("A position partially matches this session tag; ownership is ambiguous and reconciliation is blocked.")
    return {
        "session_id": session_id, "profile_id": ownership["profile_id"],
        "broker": ownership["broker"], "account_id": ownership["broker_account_id"],
        "magic_number": ownership["magic_number"], "comment_tag": ownership["comment_tag"],
        "owned_positions": owned, "owned_position_count": len(owned),
        "ownership_verified": True, "order_submission_enabled": False,
        "position_closure_enabled": False,
    }

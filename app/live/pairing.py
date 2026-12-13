"""Durable, approval-gated MT5 terminal discovery and profile pairing."""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from app.db.database import get_connection

DISCOVERY_TTL_MINUTES = 10


def _now() -> datetime:
    return datetime.now(timezone.utc)


def initialise_terminal_pairing_schema() -> None:
    with get_connection() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS live_terminal_discoveries (
                request_id TEXT PRIMARY KEY,
                profile_id TEXT NOT NULL,
                broker TEXT NOT NULL CHECK (broker IN ('EXNESS','HEADWAY')),
                account_id TEXT NOT NULL,
                terminal_id TEXT NOT NULL,
                server_name TEXT NOT NULL,
                account_trade_mode TEXT NOT NULL DEFAULT 'UNKNOWN',
                platform TEXT NOT NULL DEFAULT 'MT5',
                state TEXT NOT NULL CHECK (state IN ('PENDING','APPROVED','REJECTED','EXPIRED')),
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                decided_at TEXT
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_live_terminal_discoveries_profile_state
            ON live_terminal_discoveries(profile_id, state, created_at DESC)
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS live_terminal_pairing_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                request_id TEXT NOT NULL,
                event TEXT NOT NULL,
                broker TEXT NOT NULL,
                account_id TEXT NOT NULL,
                terminal_id TEXT NOT NULL,
                server_name TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)


def _expire_pending(db, now_iso: str) -> None:
    db.execute("""
        UPDATE live_terminal_discoveries SET state='EXPIRED'
        WHERE state='PENDING' AND expires_at <= ?
    """, (now_iso,))


def create_terminal_discovery(profile_id: str, identity: dict[str, Any]) -> dict[str, Any]:
    initialise_terminal_pairing_schema()
    profile_id = str(profile_id or "").strip()
    broker = str(identity.get("broker") or "").upper()
    account_id = str(identity.get("account_id") or "").strip()
    terminal_id = str(identity.get("terminal_id") or "").strip()
    server_name = str(identity.get("server") or "").strip()
    mode = str(identity.get("account_trade_mode") or "UNKNOWN").upper()
    platform = str(identity.get("platform") or "MT5").upper()
    if not profile_id or len(profile_id) > 80:
        raise ValueError("A valid KITT profile is required.")
    if broker not in {"EXNESS", "HEADWAY"} or not account_id or len(account_id) > 120:
        raise ValueError("A supported broker and valid account identity are required.")
    if len(terminal_id) < 16 or len(terminal_id) > 128:
        raise ValueError("A stable MT5 terminal ID is required.")
    if not server_name or len(server_name) > 120 or mode not in {"DEMO", "CONTEST", "REAL", "UNKNOWN"} or platform != "MT5":
        raise ValueError("MT5 server, account mode and platform identity are invalid.")
    # Repeated startup discovery from the already pinned terminal is idempotent.
    from app.live.accounts import get_profile_broker_binding
    binding = get_profile_broker_binding(profile_id)
    if (
        binding.get("broker") == broker
        and str(binding.get("account_id") or "") == account_id
        and str(binding.get("server_name") or "").casefold() == server_name.casefold()
        and str(binding.get("terminal_id") or "") == terminal_id
    ):
        return {
            "request_id": "", "profile_id": profile_id, "broker": broker,
            "account_id": account_id, "terminal_id": terminal_id,
            "server_name": server_name, "account_trade_mode": mode,
            "platform": platform, "state": "APPROVED",
            "already_paired": True,
        }
    now = _now()
    now_iso = now.isoformat()
    expires = (now + timedelta(minutes=DISCOVERY_TTL_MINUTES)).isoformat()
    request_id = secrets.token_hex(24)
    with get_connection() as db:
        _expire_pending(db, now_iso)
        existing = db.execute("""
            SELECT request_id, profile_id, broker, account_id, terminal_id, server_name,
                   account_trade_mode, state, expires_at
            FROM live_terminal_discoveries
            WHERE profile_id=? AND broker=? AND account_id=? AND terminal_id=?
              AND server_name=? AND state='PENDING' AND expires_at>?
            ORDER BY created_at DESC LIMIT 1
        """, (profile_id, broker, account_id, terminal_id, server_name, now_iso)).fetchone()
        if existing:
            return dict(existing)
        db.execute("""
            INSERT INTO live_terminal_discoveries
            (request_id,profile_id,broker,account_id,terminal_id,server_name,
             account_trade_mode,platform,state,created_at,expires_at)
            VALUES (?,?,?,?,?,?,?,?,'PENDING',?,?)
        """, (request_id, profile_id, broker, account_id, terminal_id, server_name,
              mode, platform, now_iso, expires))
        db.execute("""
            INSERT INTO live_terminal_pairing_audit
            (profile_id,request_id,event,broker,account_id,terminal_id,server_name,created_at)
            VALUES (?,?, 'DISCOVERED',?,?,?,?,?)
        """, (profile_id, request_id, broker, account_id, terminal_id, server_name, now_iso))
    return {
        "request_id": request_id, "profile_id": profile_id, "broker": broker,
        "account_id": account_id, "terminal_id": terminal_id,
        "server_name": server_name, "account_trade_mode": mode,
        "platform": platform, "state": "PENDING", "expires_at": expires,
    }


def list_pending_terminal_discoveries(profile_id: str) -> list[dict[str, Any]]:
    initialise_terminal_pairing_schema()
    now_iso = _now().isoformat()
    with get_connection() as db:
        _expire_pending(db, now_iso)
        rows = db.execute("""
            SELECT request_id,profile_id,broker,account_id,terminal_id,server_name,
                   account_trade_mode,platform,state,created_at,expires_at
            FROM live_terminal_discoveries
            WHERE profile_id=? AND state='PENDING' AND expires_at>?
            ORDER BY created_at DESC LIMIT 10
        """, (profile_id, now_iso)).fetchall()
    return [dict(row) for row in rows]


def approve_terminal_discovery(profile_id: str, request_id: str) -> dict[str, Any]:
    from app.live.accounts import bind_profile_broker, get_profile_broker_binding
    initialise_terminal_pairing_schema()
    now_iso = _now().isoformat()
    # Read and validate before opening the write transaction. Account binding
    # uses its own transaction and must not be nested under this SQLite write.
    with get_connection() as db:
        _expire_pending(db, now_iso)
        row = db.execute("""
            SELECT * FROM live_terminal_discoveries
            WHERE request_id=? AND profile_id=? AND state='PENDING' AND expires_at>?
        """, (request_id, profile_id, now_iso)).fetchone()
        if row is None:
            raise ValueError("Discovery request is missing, expired, or already decided.")
        discovery = dict(row)
    current = get_profile_broker_binding(profile_id)
    same_binding = (
        current.get("broker") == discovery["broker"]
        and str(current.get("account_id") or "") == discovery["account_id"]
        and str(current.get("server_name") or "").casefold() == discovery["server_name"].casefold()
        and str(current.get("terminal_id") or "") == discovery["terminal_id"]
    )
    if current.get("broker") and not same_binding:
        raise ValueError("A different broker account or terminal is already paired. Explicitly unbind/replace it before approving this discovery.")
    bind_profile_broker(
        profile_id, discovery["broker"], discovery["account_id"],
        replace_existing=False, server_name=discovery["server_name"],
    )
    with get_connection() as db:
        changed = db.execute("""
            UPDATE live_terminal_discoveries SET state='APPROVED',decided_at=?
            WHERE request_id=? AND profile_id=? AND state='PENDING' AND expires_at>?
        """, (now_iso, request_id, profile_id, now_iso)).rowcount
        if changed != 1:
            raise ValueError("Discovery request expired or was decided concurrently; review the pending list.")
        db.execute("""
            UPDATE live_broker_profiles SET terminal_id=?,updated_at=?
            WHERE profile_id=? AND broker=? AND account_id=? AND server_name=?
        """, (discovery["terminal_id"], now_iso, profile_id, discovery["broker"],
              discovery["account_id"], discovery["server_name"]))
        db.execute("""
            INSERT INTO live_terminal_pairing_audit
            (profile_id,request_id,event,broker,account_id,terminal_id,server_name,created_at)
            VALUES (?,?, 'APPROVED',?,?,?,?,?)
        """, (profile_id, request_id, discovery["broker"], discovery["account_id"],
              discovery["terminal_id"], discovery["server_name"], now_iso))
    return get_profile_broker_binding(profile_id)


def reject_terminal_discovery(profile_id: str, request_id: str) -> dict[str, Any]:
    initialise_terminal_pairing_schema()
    now_iso = _now().isoformat()
    with get_connection() as db:
        _expire_pending(db, now_iso)
        row = db.execute("""
            SELECT * FROM live_terminal_discoveries
            WHERE request_id=? AND profile_id=? AND state='PENDING' AND expires_at>?
        """, (request_id, profile_id, now_iso)).fetchone()
        if row is None:
            raise ValueError("Discovery request is missing, expired, or already decided.")
        db.execute("""
            UPDATE live_terminal_discoveries SET state='REJECTED',decided_at=?
            WHERE request_id=? AND profile_id=? AND state='PENDING'
        """, (now_iso, request_id, profile_id))
        db.execute("""
            INSERT INTO live_terminal_pairing_audit
            (profile_id,request_id,event,broker,account_id,terminal_id,server_name,created_at)
            VALUES (?,?, 'REJECTED',?,?,?,?,?)
        """, (profile_id, request_id, row["broker"], row["account_id"], row["terminal_id"], row["server_name"], now_iso))
    return {"request_id": request_id, "state": "REJECTED"}


def read_terminal_pairing_audit(profile_id: str, limit: int = 100) -> list[dict[str, Any]]:
    initialise_terminal_pairing_schema()
    with get_connection() as db:
        rows = db.execute("""
            SELECT event,broker,account_id,terminal_id,server_name,created_at
            FROM live_terminal_pairing_audit WHERE profile_id=?
            ORDER BY id DESC LIMIT ?
        """, (profile_id, max(1, min(int(limit), 500)))).fetchall()
    return [dict(row) for row in rows]

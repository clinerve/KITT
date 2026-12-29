"""Durable per-position Quick management state.

Only broker-session positions with a persisted session ownership binding are
accepted. Callers must first reconcile a fresh, complete authenticated MT5
snapshot and supply position-level net P/L whose attributable costs are known.
This module stores state and returns a decision; it never sends broker commands.
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Any

from app.db.database import get_connection
from app.live.bridge import get_bridge_status
from app.services.quick_exit_coordinator import evaluate_quick_position_exit
from app.services.quick_session_ownership import (
    get_quick_session_ownership, identify_session_positions,
)
from app.services.quick_trading import initialise_quick_session_schema


def initialise_quick_position_state_schema() -> None:
    initialise_quick_session_schema()
    with get_connection() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS quick_position_management_state (
                session_id TEXT NOT NULL,
                position_identifier TEXT NOT NULL,
                position_ticket TEXT NOT NULL,
                symbol TEXT NOT NULL CHECK(symbol IN ('EURUSD', 'XAUUSD')),
                direction TEXT NOT NULL CHECK(direction IN ('BUY', 'SELL')),
                volume REAL NOT NULL CHECK(volume > 0),
                peak_net_profit REAL NOT NULL DEFAULT 0,
                last_net_profit REAL NOT NULL,
                selected_tier TEXT,
                trailing_enabled INTEGER NOT NULL CHECK(trailing_enabled IN (0, 1)),
                exit_reason TEXT,
                first_seen_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(session_id, position_identifier)
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_quick_position_management_session
            ON quick_position_management_state(session_id, updated_at)
        """)


def record_quick_position_observation(
    session_id: str,
    *,
    position_identifier: str,
    position_ticket: str,
    symbol: str,
    direction: str,
    volume: float,
    current_net_profit: float,
    selected_tier: str | None = None,
    runner_evidence: dict[str, Any] | None = None,
    protective_stop_triggered: bool = False,
    session_target_reached: bool = False,
    session_deadline_reached: bool = False,
    snapshot_verified: bool = False,
    net_profit_verified: bool = False,
    now: str,
) -> dict[str, Any]:
    """Atomically persist the monotonic peak and evaluate one position exit.

    The two verification flags are mandatory assertions from the reconciliation
    caller, not substitutes for bridge authentication or deal-history checks.
    """
    if snapshot_verified is not True or net_profit_verified is not True:
        raise ValueError("A verified complete broker snapshot and attributable position net P/L are required.")
    if not isinstance(now, str) or not now.strip():
        raise ValueError("A UTC observation timestamp is required.")
    try:
        observed_at = datetime.fromisoformat(now.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("A valid timezone-aware UTC observation timestamp is required.") from error
    if observed_at.tzinfo is None or observed_at.utcoffset() is None:
        raise ValueError("A valid timezone-aware UTC observation timestamp is required.")
    if not isinstance(position_identifier, str) or not position_identifier.isdigit():
        raise ValueError("A stable numeric MT5 position identifier is required.")
    if not isinstance(position_ticket, str) or not position_ticket.isdigit():
        raise ValueError("A numeric MT5 position ticket is required.")
    if symbol not in {"EURUSD", "XAUUSD"} or direction not in {"BUY", "SELL"}:
        raise ValueError("Position symbol or direction is outside the KITT allowlist.")
    if isinstance(volume, bool) or not math.isfinite(float(volume)) or float(volume) <= 0:
        raise ValueError("Position volume must be finite and positive.")
    if isinstance(current_net_profit, bool) or not math.isfinite(float(current_net_profit)):
        raise ValueError("Position net profit must be finite.")

    ownership = get_quick_session_ownership(session_id)
    if ownership is None:
        raise ValueError("A persisted broker Quick session ownership binding is required.")
    bridge = get_bridge_status(ownership["profile_id"])
    if (
        bridge.get("connected") is not True
        or bridge.get("authenticated") is not True
        or bridge.get("account_snapshot_usable") is not True
        or bridge.get("positions_truncated") is not False
    ):
        raise ValueError("A fresh authenticated complete MT5 position snapshot is required.")
    owned_positions = identify_session_positions(session_id, bridge)["owned_positions"]
    verified_position = next(
        (item for item in owned_positions
         if str(item.get("position_id") or "") == position_identifier),
        None,
    )
    if verified_position is None or str(verified_position.get("ticket") or "") != position_ticket:
        raise ValueError("The position is not present under this session's verified stable ownership identity.")
    if (
        verified_position.get("symbol") != symbol
        or verified_position.get("direction") != direction
        or not math.isclose(float(verified_position.get("volume") or 0), float(volume), rel_tol=0, abs_tol=1e-9)
    ):
        raise ValueError("Position details differ from the latest authenticated MT5 snapshot.")
    initialise_quick_position_state_schema()
    with get_connection() as db:
        db.execute("BEGIN IMMEDIATE")
        session = db.execute("""
            SELECT status, equity_reference, profit_trailing_enabled
            FROM quick_trading_sessions WHERE id=?
        """, (session_id,)).fetchone()
        if session is None:
            raise ValueError("Quick Trading session was not found.")
        if session["status"] != "RUNNING":
            raise ValueError("Only a RUNNING Quick session can update position-management state.")
        equity = session["equity_reference"]
        if equity is None or not math.isfinite(float(equity)) or float(equity) <= 0:
            raise ValueError("A valid immutable session-start equity reference is required.")
        existing = db.execute("""
            SELECT * FROM quick_position_management_state
            WHERE session_id=? AND position_identifier=?
        """, (session_id, position_identifier)).fetchone()
        if existing is not None:
            if bool(existing["trailing_enabled"]) != bool(session["profit_trailing_enabled"]):
                raise ValueError("Persisted trailing preference conflicts with the immutable session setting.")
            if existing["symbol"] != symbol or existing["direction"] != direction:
                raise ValueError("Stable position identifier changed symbol or direction; management is blocked.")
            prior_peak = float(existing["peak_net_profit"])
            first_seen_at = existing["first_seen_at"]
        else:
            prior_peak = 0.0
            first_seen_at = now

        decision = evaluate_quick_position_exit(
            current_net_profit=float(current_net_profit),
            peak_net_profit=prior_peak,
            equity_reference=float(equity),
            selected_tier=selected_tier,
            trailing_enabled=bool(session["profit_trailing_enabled"]),
            protective_stop_triggered=protective_stop_triggered,
            session_target_reached=session_target_reached,
            session_deadline_reached=session_deadline_reached,
            position_direction=direction,
            runner_evidence=runner_evidence,
        )
        db.execute("""
            INSERT INTO quick_position_management_state (
                session_id, position_identifier, position_ticket, symbol, direction,
                volume, peak_net_profit, last_net_profit, selected_tier,
                trailing_enabled, exit_reason, first_seen_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id, position_identifier) DO UPDATE SET
                position_ticket=excluded.position_ticket,
                volume=excluded.volume,
                peak_net_profit=MAX(quick_position_management_state.peak_net_profit,
                                    excluded.peak_net_profit),
                last_net_profit=excluded.last_net_profit,
                selected_tier=excluded.selected_tier,
                exit_reason=excluded.exit_reason,
                updated_at=excluded.updated_at
        """, (
            session_id, position_identifier, position_ticket, symbol, direction,
            float(volume), decision["peak_net_profit"], float(current_net_profit),
            decision["selected_tier"], int(bool(session["profit_trailing_enabled"])),
            decision["reason"], first_seen_at, now,
        ))
        persisted = db.execute("""
            SELECT * FROM quick_position_management_state
            WHERE session_id=? AND position_identifier=?
        """, (session_id, position_identifier)).fetchone()
    result = dict(persisted)
    result["decision"] = decision
    result["ownership_verified"] = True
    result["broker_command_queued"] = False
    return result


def list_quick_position_management_state(session_id: str) -> list[dict[str, Any]]:
    initialise_quick_position_state_schema()
    with get_connection() as db:
        rows = db.execute("""
            SELECT * FROM quick_position_management_state
            WHERE session_id=? ORDER BY first_seen_at, position_identifier
        """, (session_id,)).fetchall()
    return [dict(row) for row in rows]

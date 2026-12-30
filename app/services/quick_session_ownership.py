"""Persisted Quick Trading session ownership tags for broker-safe MT5 reconciliation."""
from __future__ import annotations

import hashlib
import math
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any

from app.db.database import get_connection
from app.live.accounts import get_profile_broker
from app.live.bridge import get_bridge_deal_history, get_bridge_status
from app.live.execution_commands import (
    BROKER_COMMANDS_ENABLED, BROKER_ORDER_SUBMISSION_ENABLED, QUICK_ENTRY_SUBMISSION_ENABLED, _execution_terminal, _position_management_terminal,
    queue_demo_position_management, queue_quick_session_entry,
)
from app.live.signal_delivery import _matching_terminal
from app.services.quick_trading import (
    calculate_bridge_aware_volume, complete_quick_session,
    derive_broker_sizing_inputs, evaluate_quick_session, get_quick_session,
    refresh_closing_quick_session_pnl, request_quick_session_close_if_deadline,
)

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
    if session.get("execution_mode") != "BROKER_EXECUTION":
        raise ValueError("Broker ownership can only be bound to a BROKER_EXECUTION session.")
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
    if bridge.get("account_snapshot_usable") is not True:
        raise ValueError("A complete authenticated MT5 account snapshot is required before session ownership can be bound.")
    return {
        "profile_id": profile_id, "broker": broker,
        "broker_account_id": account_id, "server_name": server,
    }


def bind_quick_session_ownership(
    session_id: str, profile_id: str, *, now: datetime | None = None
) -> dict[str, Any]:
    """Create one immutable broker/account identity; execution still follows account-mode gates."""
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("A Quick Trading session ID is required.")
    if not isinstance(profile_id, str) or not profile_id.strip():
        raise ValueError("A broker profile ID is required.")
    initialise_quick_ownership_schema()
    with get_connection() as db:
        existing_binding = db.execute(
            "SELECT profile_id FROM quick_session_execution_ownership WHERE session_id=?",
            (session_id,),
        ).fetchone()
    if existing_binding is not None and existing_binding["profile_id"] != profile_id:
        raise ValueError("A Quick Trading session cannot be rebound to another broker account.")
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
    seen_owned_position_ids: set[str] = set()
    for position in positions:
        if not isinstance(position, dict):
            raise ValueError("Bridge position snapshot contains a malformed position.")
        ticket = str(position.get("ticket") or "")
        if not ticket or ticket in seen:
            raise ValueError("Bridge position snapshot contains a missing or duplicate ticket.")
        seen.add(ticket)
        magic_match = position.get("magic") == ownership["magic_number"]
        position_comment = str(position.get("comment") or "")
        comment_match = (
            position_comment == ownership["comment_tag"]
            or position_comment.startswith(ownership["comment_tag"] + ":")
        )
        if magic_match and comment_match:
            # MT5 position tickets may change while POSITION_IDENTIFIER stays
            # stable. Duplicate stable IDs in one snapshot are ambiguous.
            position_id = str(position.get("position_id") or "")
            if position_id and position_id in seen_owned_position_ids:
                raise ValueError("Bridge position snapshot contains duplicate stable position identifiers.")
            if position_id:
                seen_owned_position_ids.add(position_id)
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



def reconcile_quick_session_pnl(session_id: str) -> dict[str, Any]:
    """Reconcile Quick Trading P/L only from complete, authenticated broker snapshots."""
    session = get_quick_session(session_id)
    if session is None:
        raise ValueError("Quick Trading session was not found.")
    if session.get("status") not in {"RUNNING", "CLOSING"}:
        raise ValueError("Only an active Quick Trading session can reconcile P/L.")
    if session.get("execution_mode") != "BROKER_EXECUTION":
        raise ValueError("Broker P/L reconciliation requires a BROKER_EXECUTION session.")

    ownership = get_quick_session_ownership(session_id)
    if ownership is None:
        raise ValueError("Quick Trading session has no persisted broker ownership identity.")

    bridge = get_bridge_status(ownership["profile_id"])
    if (
        bridge.get("connected") is not True
        or bridge.get("authenticated") is not True
        or bridge.get("account_snapshot_usable") is not True
        or bridge.get("positions_snapshot_present") is not True
        or bridge.get("positions_truncated") is not False
    ):
        raise ValueError("A complete authenticated broker position snapshot is required for Quick reconciliation.")
    positions_result = identify_session_positions(session_id, bridge)
    if str(bridge.get("account_currency") or "").upper() != "USD":
        raise ValueError("Quick Trading P/L reconciliation requires a USD broker account.")

    started = datetime.fromisoformat(str(session["started_at"]).replace("Z", "+00:00"))
    if started.tzinfo is None:
        raise ValueError("Quick Trading session start time is missing its timezone.")
    started_msc = int(started.timestamp() * 1000)

    history = get_bridge_deal_history(
        ownership["profile_id"], limit=1000, since_time_msc=started_msc
    )
    if history.get("connected") is not True:
        raise ValueError("Authenticated bridge deal history is unavailable.")
    if history.get("deal_history_truncated") is True:
        raise ValueError("Broker deal history is truncated; session P/L cannot be reconciled safely.")
    deals = history.get("deals")
    if not isinstance(deals, list):
        raise ValueError("Broker deal history snapshot is malformed.")
    reported_count = history.get("deal_count")
    if isinstance(reported_count, bool) or not isinstance(reported_count, int) or reported_count < len(deals):
        raise ValueError("Broker deal history count is invalid.")
    if reported_count != len(deals):
        raise ValueError("Broker deal history is incomplete; session P/L cannot be reconciled safely.")

    realised_profit = 0.0
    commission_and_fees = 0.0
    seen_tickets: set[str] = set()
    for deal in deals:
        if not isinstance(deal, dict):
            raise ValueError("Broker deal history contains a malformed deal.")
        ticket = str(deal.get("ticket") or "")
        if not ticket or ticket in seen_tickets:
            raise ValueError("Broker deal history contains a missing or duplicate ticket.")
        seen_tickets.add(ticket)
        magic_match = deal.get("magic") == ownership["magic_number"]
        deal_comment = str(deal.get("comment") or "")
        comment_match = (
            deal_comment == ownership["comment_tag"]
            or deal_comment.startswith(ownership["comment_tag"] + ":")
        )
        if magic_match != comment_match:
            raise ValueError("A broker deal partially matches this session tag; P/L reconciliation is ambiguous.")
        if not (magic_match and comment_match):
            continue
        time_msc = deal.get("time_msc")
        if isinstance(time_msc, bool) or not isinstance(time_msc, int) or time_msc <= 0:
            raise ValueError("Session-owned broker deal has an invalid timestamp.")
        if time_msc < started_msc:
            continue
        values = (deal.get("profit"), deal.get("commission"), deal.get("swap"), deal.get("fee"))
        try:
            profit, commission, swap, fee = (float(value) for value in values)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("Session-owned broker deal contains invalid P/L values.")
        if not all(math.isfinite(value) for value in (profit, commission, swap, fee)):
            raise ValueError("Session-owned broker deal contains non-finite P/L values.")
        realised_profit += profit + swap
        commission_and_fees += commission + fee

    owned_positions = positions_result["owned_positions"]
    floating_profit = 0.0
    for position in owned_positions:
        try:
            profit = float(position["profit"])
            swap = float(position["swap"])
        except (KeyError, TypeError, ValueError, OverflowError):
            raise ValueError("Session-owned open position contains invalid floating P/L.")
        if not math.isfinite(profit) or not math.isfinite(swap):
            raise ValueError("Session-owned open position contains non-finite floating P/L.")
        floating_profit += profit + swap

    # Keep positive rebates in realised P/L and represent only net charges as costs.
    realised_profit += max(0.0, commission_and_fees)
    costs = max(0.0, -commission_and_fees)
    persist_pnl = (
        refresh_closing_quick_session_pnl
        if session.get("status") == "CLOSING"
        else evaluate_quick_session
    )
    updated = persist_pnl(
        session_id,
        realised_pnl=realised_profit,
        floating_pnl=floating_profit,
        costs=costs,
    )
    return {
        "session": updated,
        "ownership_verified": True,
        "owned_position_count": positions_result["owned_position_count"],
        "reconciled_deal_count": sum(
            1 for deal in deals
            if deal.get("magic") == ownership["magic_number"]
            and (
                deal.get("comment") == ownership["comment_tag"]
                or str(deal.get("comment") or "").startswith(ownership["comment_tag"] + ":")
            )
            and isinstance(deal.get("time_msc"), int)
            and deal["time_msc"] >= started_msc
        ),
        "realised_pnl": realised_profit,
        "floating_pnl": floating_profit,
        "costs": costs,
        "net_session_pnl": realised_profit + floating_profit - costs,
        "execution_enabled": False,
        "order_submission_enabled": False,
        "position_closure_enabled": False,
    }



def process_quick_broker_session(session_id: str) -> dict[str, Any]:
    """Reconcile one broker-bound session and queue only its own account-bound position closures."""
    session = get_quick_session(session_id)
    if session is None:
        raise ValueError("Quick Trading session was not found.")
    if session.get("execution_mode") != "BROKER_EXECUTION":
        raise ValueError("Broker session processing requires a BROKER_EXECUTION session.")
    if session.get("status") not in {"RUNNING", "CLOSING"}:
        return {"session": session, "status": session["status"].lower(),
                "close_commands": [], "order_submission_enabled": False}

    reconciliation_error: str | None = None
    try:
        reconciliation = reconcile_quick_session_pnl(session_id)
        session = reconciliation["session"]
    except Exception as error:
        # Deal-history completeness is required to calculate session P/L, but
        # it must not prevent an already-requested close or an expired session
        # deadline from initiating account-bound position closure.
        if session.get("status") == "RUNNING":
            session = request_quick_session_close_if_deadline(session_id)
            if session.get("status") != "CLOSING":
                raise
        elif session.get("status") != "CLOSING":
            raise
        reconciliation_error = str(error)[:240]
        reconciliation = {
            "status": "blocked",
            "error": reconciliation_error,
            "session": session,
        }
    queued: list[dict[str, Any]] = []
    if session.get("status") == "CLOSING":
        ownership = get_quick_session_ownership(session_id)
        if ownership is None:
            raise ValueError("Quick Trading session has no persisted broker ownership identity.")
        bridge = get_bridge_status(ownership["profile_id"])
        if (
            bridge.get("connected") is not True
            or bridge.get("authenticated") is not True
            or bridge.get("account_snapshot_usable") is not True
            or bridge.get("positions_snapshot_present") is not True
            or bridge.get("positions_truncated") is not False
        ):
            raise ValueError("A complete authenticated MT5 position snapshot is required to close a Quick session.")
        positions = identify_session_positions(session_id, bridge)["owned_positions"]
        for position in positions:
            if not BROKER_COMMANDS_ENABLED:
                break
            ticket = str(position.get("ticket") or "")
            volume = float(position.get("volume") or 0)
            if not ticket or not math.isfinite(volume) or volume <= 0:
                raise ValueError("A session-owned position has invalid ticket or volume data.")
            queued.append(queue_demo_position_management(
                ownership["profile_id"], action="CLOSE",
                position_ticket=ticket, close_volume=volume,
                owner_magic=int(ownership["magic_number"]),
                owner_comment=str(position.get("comment") or ""),
            ))
        if not positions:
            if reconciliation_error is not None:
                # The broker snapshot proves this session is flat, but final
                # P/L remains unverified. Keep the session lock in CLOSING and
                # retry reconciliation on the next cycle before completion.
                return {
                    "status": "closing_reconciliation_pending",
                    "session": session,
                    "reconciliation": reconciliation,
                    "reconciliation_error": reconciliation_error,
                    "close_commands": [],
                    "owned_positions_remaining": 0,
                    "all_session_positions_closed": True,
                    "order_submission_enabled": False,
                    "position_closure_enabled": bool(BROKER_COMMANDS_ENABLED),
                }
            closure = confirm_quick_session_closure(session_id)
            return {
                "status": "completed", "session": closure["session"],
                "reconciliation": closure["final_reconciliation"],
                "close_commands": [], "all_session_positions_closed": True,
                "order_submission_enabled": False, "position_closure_enabled": True,
            }
        return {
            "status": (
                "closing_commands_queued" if queued
                else "closing_execution_disabled" if not BROKER_COMMANDS_ENABLED
                else "closing_waiting"
            ),
            "session": session, "reconciliation": reconciliation,
            "reconciliation_error": reconciliation_error,
            "close_commands": queued, "owned_positions_remaining": len(positions),
            "all_session_positions_closed": False,
            "order_submission_enabled": False,
            "position_closure_enabled": bool(BROKER_COMMANDS_ENABLED),
        }
    ownership = get_quick_session_ownership(session_id)
    if ownership is None:
        raise ValueError("Quick Trading session has no persisted broker ownership identity.")
    binding = get_profile_broker(ownership["profile_id"])
    bridge = get_bridge_status(ownership["profile_id"])
    broker_terminal_ready = _position_management_terminal(ownership["profile_id"], binding, bridge)
    terminal_identity_matches = _matching_terminal(binding, bridge)
    entry_authorized = BROKER_COMMANDS_ENABLED and BROKER_ORDER_SUBMISSION_ENABLED and QUICK_ENTRY_SUBMISSION_ENABLED and _execution_terminal(ownership["profile_id"], binding, bridge)
    entry_gate_blockers: list[str] = []
    if not BROKER_COMMANDS_ENABLED:
        entry_gate_blockers.append("BROKER_COMMANDS_DISABLED")
    if not BROKER_ORDER_SUBMISSION_ENABLED:
        entry_gate_blockers.append("BROKER_ORDER_SUBMISSION_DISABLED_DURING_VALIDATION")
    if not QUICK_ENTRY_SUBMISSION_ENABLED:
        entry_gate_blockers.append("QUICK_ORDER_SUBMISSION_DISABLED_DURING_VALIDATION")
    if bridge.get("account_trade_mode") not in {"DEMO", "REAL"}:
        entry_gate_blockers.append("MT5_ACCOUNT_MODE_NOT_SUPPORTED")
    if bridge.get("connected") is not True or bridge.get("authenticated") is not True:
        entry_gate_blockers.append("MT5_TERMINAL_NOT_AUTHENTICATED")
    if not terminal_identity_matches:
        entry_gate_blockers.append("MT5_TERMINAL_IDENTITY_MISMATCH")
    if bridge.get("account_snapshot_usable") is not True:
        entry_gate_blockers.append("MT5_ACCOUNT_SNAPSHOT_INCOMPLETE")
    if bridge.get("trading_allowed") is not True:
        entry_gate_blockers.append("MT5_TRADING_NOT_ALLOWED")
    if entry_authorized:
        entry_gate_blockers = []
    quick_opportunity: dict[str, Any] = {"status": "held", "reason": "QUICK_SCANNER_NOT_RUN"}
    try:
        from app.services.quick_opportunity_pipeline import scan_and_publish_quick_opportunity
        quick_opportunity = scan_and_publish_quick_opportunity(
            ownership["profile_id"], symbol="XAUUSD",
        )
    except Exception as opportunity_error:
        # Opportunity discovery must not interrupt independent position
        # reconciliation or the guarded closure lifecycle.
        quick_opportunity = {
            "status": "error", "error": str(opportunity_error)[:240],
        }
    try:
        from app.services.quick_position_management import process_quick_session_position_exits
        position_exit_management = process_quick_session_position_exits(
            session_id, opportunity=quick_opportunity,
        )
    except Exception as position_error:
        position_exit_management = {
            "status": "blocked",
            "error": str(position_error)[:240],
            "decisions": [], "close_commands": [],
            "order_submission_enabled": False,
        }
    position_exit_pending = bool(
        position_exit_management.get("status") == "blocked"
        or position_exit_management.get("close_commands")
        or any(
            item.get("decision") == "CLOSE"
            for item in position_exit_management.get("decisions", [])
            if isinstance(item, dict)
        )
    )
    if position_exit_pending:
        entry_authorized = False
        if "QUICK_POSITION_EXIT_PENDING_OR_BLOCKED" not in entry_gate_blockers:
            entry_gate_blockers.append("QUICK_POSITION_EXIT_PENDING_OR_BLOCKED")
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_connection() as db:
        candidates = db.execute("""
            SELECT signal_id FROM live_bridge_signals
            WHERE profile_id=? AND broker=? AND account_id=?
              AND owner_strategy='QUICK'
              AND state='ACKNOWLEDGED' AND expires_at>?
            ORDER BY created_at ASC LIMIT 10
        """, (
            ownership["profile_id"], ownership["broker"],
            ownership["broker_account_id"], now_iso,
        )).fetchall()
    entry_commands: list[dict[str, Any]] = []
    entry_rejections: list[dict[str, str]] = []
    if entry_authorized:
        for candidate in candidates:
            signal_id = str(candidate["signal_id"])
            try:
                entry_commands.append(queue_quick_session_entry(
                    ownership["profile_id"], session_id, signal_id
                ))
            except ValueError as error:
                # Keep rejected candidates visible; never weaken the execution gates.
                entry_rejections.append({
                    "signal_id": signal_id,
                    "reason": str(error)[:240],
                })
    return {
        "status": "running", "session": session,
        "reconciliation": reconciliation, "close_commands": [],
        "quick_opportunity": quick_opportunity,
        "position_exit_management": position_exit_management,
        "position_close_commands": position_exit_management.get("close_commands", []),
        "entry_commands": entry_commands,
        "entry_rejections": entry_rejections,
        "entry_candidates_seen": len(candidates),
        "entry_authorized": entry_authorized,
        "entry_gate_blockers": entry_gate_blockers,
        "broker_entry_armed": bridge.get("broker_entry_armed") is True,
        "terminal_ready": bool(broker_terminal_ready),
        "order_submission_enabled": entry_authorized,
        "position_closure_enabled": bool(BROKER_COMMANDS_ENABLED),
        "execution_blocker": None if entry_authorized else (
            entry_gate_blockers[0] if entry_gate_blockers else "ENTRY_GATE_CLOSED"
        ),
    }


def reconcile_active_quick_broker_sessions(profile_id: str) -> dict[str, Any]:
    """Reconcile active broker Quick sessions without queuing entries or exits."""
    from app.services.quick_trading import list_active_quick_sessions

    if not isinstance(profile_id, str) or not profile_id.strip():
        raise ValueError("A broker profile is required for Quick reconciliation.")
    results: list[dict[str, Any]] = []
    profile_prefix = f"broker:{profile_id}:"
    for session in list_active_quick_sessions("BROKER_EXECUTION"):
        session_id = str(session.get("id") or "")
        account_key = str(session.get("account_id") or "")
        # Broker Quick session account keys are profile-scoped. Do not let
        # another profile's sessions block this profile's recovery.
        if not account_key.startswith(profile_prefix):
            continue
        try:
            ownership = get_quick_session_ownership(session_id)
            if ownership is None:
                results.append({
                    "session_id": session_id, "status": "blocked",
                    "reason": "ACTIVE_QUICK_SESSION_OWNERSHIP_MISSING",
                })
                continue
            if ownership.get("profile_id") != profile_id:
                results.append({
                    "session_id": session_id, "status": "blocked",
                    "reason": "QUICK_SESSION_PROFILE_IDENTITY_MISMATCH",
                })
                continue
            reconciliation = reconcile_quick_session_pnl(session_id)
            if reconciliation.get("ownership_verified") is not True:
                raise ValueError("Quick position ownership could not be verified.")
            owned_count = int(reconciliation.get("owned_position_count", 0) or 0)
            reconciled_session = reconciliation.get("session") or {}
            if reconciled_session.get("status") == "CLOSING":
                if owned_count:
                    results.append({
                        "session_id": session_id, "status": "blocked",
                        "reason": "QUICK_SESSION_CLOSING_POSITIONS_REMAIN",
                        "owned_position_count": owned_count,
                    })
                    continue
                closure = confirm_quick_session_closure(session_id)
                if closure.get("all_session_positions_closed") is not True:
                    raise ValueError("Quick closing session has not been confirmed flat.")
            results.append({
                "session_id": session_id, "status": "reconciled",
                "owned_position_count": owned_count,
                "reconciled_deal_count": reconciliation.get("reconciled_deal_count", 0),
                "net_session_pnl": reconciliation.get("net_session_pnl"),
                "closure_confirmed": reconciled_session.get("status") == "CLOSING" and owned_count == 0,
            })
        except Exception as error:
            results.append({
                "session_id": session_id, "status": "blocked",
                "reason": str(error)[:240],
            })
    blocked = [item for item in results if item.get("status") != "reconciled"]
    return {
        "status": "blocked" if blocked else "complete",
        "profile_id": profile_id,
        "sessions_considered": len(results),
        "sessions_reconciled": len(results) - len(blocked),
        "blocked_sessions": blocked,
        "results": results,
        "order_submission_enabled": False,
        "position_management_enabled": False,
    }


def process_active_quick_broker_sessions() -> dict[str, Any]:
    """Run target/deadline and account-bound closure management for active broker Quick sessions."""
    from app.services.quick_trading import list_active_quick_sessions

    sessions = list_active_quick_sessions("BROKER_EXECUTION")
    results: list[dict[str, Any]] = []
    for session in sessions:
        try:
            results.append(process_quick_broker_session(session["id"]))
        except Exception as error:
            results.append({
                "status": "error", "session_id": session["id"],
                "error": str(error)[:250], "order_submission_enabled": False,
            })
    return {
        "status": "completed",
        "sessions_considered": len(sessions),
        "sessions_completed": sum(item.get("status") == "completed" for item in results),
        "results": results,
        "order_submission_enabled": False,
        "broker_position_management_enabled": bool(BROKER_COMMANDS_ENABLED),
    }


def confirm_quick_session_closure(session_id: str) -> dict[str, Any]:
    """Complete a closing session only after fresh broker telemetry proves it is flat."""
    session = get_quick_session(session_id)
    if session is None:
        raise ValueError("Quick Trading session was not found.")
    if session.get("status") != "CLOSING":
        raise ValueError("Only a CLOSING Quick Trading session can be closure-confirmed.")

    reconciliation = reconcile_quick_session_pnl(session_id)
    if reconciliation.get("owned_position_count") != 0:
        raise ValueError(
            "Quick Trading session still owns open broker positions; closure cannot be confirmed."
        )
    completed = complete_quick_session(
        session_id, all_session_positions_closed=True
    )
    return {
        "session": completed,
        "ownership_verified": reconciliation.get("ownership_verified") is True,
        "final_reconciliation": reconciliation,
        "all_session_positions_closed": True,
        "execution_enabled": False,
        "order_submission_enabled": False,
        "position_closure_enabled": False,
    }



def calculate_quick_session_sizing_preflight(
    session_id: str, *, symbol: str, direction: str, stop_loss: float,
    risk_budget_percent: float,
) -> dict[str, Any]:
    """Calculate size after accounting for visible EURUSD/XAUUSD position risk.

    Manual positions are never claimed or managed. Supported-symbol manual
    positions are included in the risk budget; an open position without a
    broker-side stop blocks additional sizing because its downside cannot be
    bounded safely. Other symbols are outside this bridge's telemetry scope.
    """
    session = get_quick_session(session_id)
    if session is None:
        raise ValueError("Quick Trading session was not found.")
    if session.get("status") != "RUNNING":
        raise ValueError("Sizing preflight requires a RUNNING Quick Trading session.")
    if session.get("execution_mode") != "BROKER_EXECUTION":
        raise ValueError("Broker sizing preflight requires a BROKER_EXECUTION session.")
    ownership = get_quick_session_ownership(session_id)
    if ownership is None:
        raise ValueError("Quick Trading session has no persisted broker ownership identity.")

    bridge = get_bridge_status(ownership["profile_id"])
    binding = get_profile_broker(ownership["profile_id"])
    if not _position_management_terminal(ownership["profile_id"], binding, bridge):
        raise ValueError(
            "A fresh authenticated MT5 account with trading permission is required for Quick sizing."
        )
    heartbeat_age = bridge.get("heartbeat_age_seconds")
    if (
        isinstance(heartbeat_age, bool)
        or not isinstance(heartbeat_age, (int, float))
        or not math.isfinite(float(heartbeat_age))
        or float(heartbeat_age) > 20.0
    ):
        raise ValueError("A fresh authenticated MT5 heartbeat is required for Quick sizing.")
    if (
        bridge.get("positions_snapshot_present") is not True
        or bridge.get("positions_truncated") is not False
    ):
        raise ValueError(
            "A complete, non-truncated broker position snapshot is required for Quick sizing."
        )
    ownership_result = identify_session_positions(session_id, bridge)
    positions = bridge.get("positions")
    if not isinstance(positions, list):
        raise ValueError("Broker open-position snapshot is malformed.")
    existing_risk = 0.0
    for position in positions:
        if not isinstance(position, dict):
            raise ValueError("Broker open-position snapshot contains a malformed position.")
        symbol_name = str(position.get("symbol") or "").upper()
        instrument = next(
            (item for item in bridge.get("instruments", [])
             if isinstance(item, dict) and item.get("symbol") == symbol_name),
            None,
        )
        if instrument is None or instrument.get("quote_usable") is not True:
            raise ValueError("A fresh broker instrument snapshot is required for every open position.")
        try:
            volume = float(position["volume"])
            entry = float(position["price_open"])
            stop = float(position["stop_loss"])
            side = str(position["direction"]).upper()
        except (KeyError, TypeError, ValueError, OverflowError):
            raise ValueError("Every open account position must have a valid broker-side stop loss.")
        if not all(math.isfinite(value) for value in (volume, entry, stop)) or volume <= 0 or entry <= 0 or stop <= 0:
            raise ValueError("Every open account position must have a valid broker-side stop loss.")
        if (side == "BUY" and stop >= entry) or (side == "SELL" and stop <= entry):
            # A stop at or beyond entry protects principal; it contributes no
            # remaining downside risk to this conservative preflight estimate.
            continue
        inputs = derive_broker_sizing_inputs(
            entry_price=entry,
            stop_loss=stop,
            direction=side,
            leverage=bridge.get("leverage"),
            account_currency=bridge.get("account_currency"),
            instrument=instrument,
        )
        existing_risk += volume * inputs["loss_per_lot"]
        if not math.isfinite(existing_risk):
            raise ValueError("Existing account risk calculation is non-finite.")

    sizing = calculate_bridge_aware_volume(
        bridge_snapshot=bridge,
        symbol=symbol,
        direction=direction,
        stop_loss=stop_loss,
        risk_budget_percent=risk_budget_percent,
        existing_risk=existing_risk,
    )
    return {
        "session_id": session_id,
        "broker": ownership_result["broker"],
        "account_id": ownership_result["account_id"],
        "existing_supported_symbol_risk": round(existing_risk, 8),
        "supported_symbol_position_count": len(positions),
        "risk_scope_symbols": ["EURUSD", "XAUUSD"],
        "account_wide_risk_verified": False,
        "risk_scope_notice": (
            "This estimate includes visible EURUSD and XAUUSD positions only; "
            "exposure in other instruments is outside KITT telemetry."
        ),
        "session_owned_position_count": ownership_result["owned_position_count"],
        "sizing": sizing,
        "preflight_only": True,
        "execution_enabled": False,
        "order_submission_enabled": False,
        "position_closure_enabled": False,
    }

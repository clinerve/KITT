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
from app.live.bridge import get_bridge_deal_history, get_bridge_status
from app.services.quick_exit_coordinator import evaluate_quick_position_exit
from app.services.quick_session_ownership import (
    get_quick_session_ownership, identify_session_positions,
)
from app.services.quick_trading import get_quick_session, initialise_quick_session_schema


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



def get_verified_quick_position_net_profit(
    session_id: str,
    position_identifier: str,
    *,
    estimated_exit_costs: float | None = None,
) -> dict[str, Any]:
    """Calculate one owned position's net lifetime P/L from complete MT5 records.

    MT5 floating profit/swap are combined with realized partial-close P/L and
    all booked position-linked commission, fee and swap deals. A verified
    positive exit-cost estimate is required before a net value is returned;
    booked costs alone are not a complete round-trip cost model.
    """
    if not isinstance(position_identifier, str) or not position_identifier.isdigit():
        raise ValueError("A stable numeric MT5 position identifier is required.")
    if estimated_exit_costs is not None:
        if isinstance(estimated_exit_costs, bool):
            raise ValueError("Estimated exit costs must be finite and non-negative.")
        try:
            estimated_exit_costs = float(estimated_exit_costs)
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError("Estimated exit costs must be finite and non-negative.") from error
        if not math.isfinite(estimated_exit_costs) or estimated_exit_costs < 0:
            raise ValueError("Estimated exit costs must be finite and non-negative.")

    session = get_quick_session(session_id)
    if session is None or session.get("execution_mode") != "BROKER_EXECUTION":
        raise ValueError("A persisted broker Quick session is required for position P/L attribution.")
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
    position = next(
        (item for item in owned_positions
         if str(item.get("position_id") or "") == position_identifier),
        None,
    )
    if position is None:
        raise ValueError("The position is not owned by this Quick session in the latest MT5 snapshot.")

    started = datetime.fromisoformat(str(session["started_at"]).replace("Z", "+00:00"))
    if started.tzinfo is None or started.utcoffset() is None:
        raise ValueError("Quick session start time is missing its timezone.")
    started_msc = int(started.timestamp() * 1000)
    history = get_bridge_deal_history(
        ownership["profile_id"], limit=10000, since_time_msc=started_msc
    )
    if history.get("connected") is not True or history.get("deal_history_truncated") is not False:
        raise ValueError("Complete authenticated MT5 deal history is required for position cost attribution.")
    deals = history.get("deals")
    deal_count = history.get("deal_count")
    if (
        not isinstance(deals, list)
        or isinstance(deal_count, bool)
        or not isinstance(deal_count, int)
        or deal_count != len(deals)
    ):
        raise ValueError("MT5 deal history is incomplete; position net P/L cannot be verified.")

    floating_profit = float(position.get("profit"))
    floating_swap = float(position.get("swap"))
    position_volume = float(position.get("volume"))
    opened_at_msc = position.get("opened_at_msc")
    if (
        not all(math.isfinite(value) for value in (floating_profit, floating_swap, position_volume))
        or position_volume <= 0
        or isinstance(opened_at_msc, bool)
        or not isinstance(opened_at_msc, int)
        or opened_at_msc < started_msc
    ):
        raise ValueError("The MT5 position contains invalid P/L, volume or opening-time data.")

    realised_profit = 0.0
    booked_swap = 0.0
    commission = 0.0
    fees = 0.0
    matched_deals = 0
    owned_deals: list[dict[str, Any]] = []
    seen_tickets: set[str] = set()
    for deal in deals:
        if not isinstance(deal, dict):
            raise ValueError("MT5 deal history contains a malformed deal.")
        ticket = str(deal.get("ticket") or "")
        if not ticket or ticket in seen_tickets:
            raise ValueError("MT5 deal history contains a missing or duplicate deal ticket.")
        seen_tickets.add(ticket)
        if str(deal.get("position_id") or "") != position_identifier:
            continue
        magic_match = deal.get("magic") == ownership["magic_number"]
        deal_comment = str(deal.get("comment") or "")
        comment_match = (
            deal_comment == ownership["comment_tag"]
            or deal_comment.startswith(ownership["comment_tag"] + ":")
        )
        if magic_match != comment_match:
            raise ValueError("A broker deal partially matches the session ownership tag; net P/L attribution is blocked.")
        if not (magic_match and comment_match):
            continue
        deal_time = deal.get("time_msc")
        if isinstance(deal_time, bool) or not isinstance(deal_time, int) or deal_time < started_msc:
            raise ValueError("Session-owned deal has an invalid or pre-session timestamp.")
        try:
            profit, deal_commission, deal_swap, fee = (
                float(deal.get(key)) for key in ("profit", "commission", "swap", "fee")
            )
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError("Session-owned deal contains invalid cost or P/L values.") from error
        if not all(math.isfinite(value) for value in (profit, deal_commission, deal_swap, fee)):
            raise ValueError("Session-owned deal contains non-finite cost or P/L values.")
        if deal.get("entry") not in {"IN", "OUT", "INOUT", "OUT_BY"}:
            raise ValueError("Session-owned deal has an unknown entry classification.")
        owned_deals.append(deal)
        if str(deal.get("position_id") or "") != position_identifier:
            continue
        if deal.get("symbol") != position.get("symbol"):
            raise ValueError("Position-linked deal symbol differs from the open MT5 position.")
        realised_profit += profit
        booked_swap += deal_swap
        commission += deal_commission
        fees += fee
        matched_deals += 1

    if matched_deals == 0:
        raise ValueError("No complete position-linked deal history is available for this open position.")
    exit_cost_rates: list[float] = []
    for deal in owned_deals:
        if deal.get("symbol") != position.get("symbol") or deal.get("entry") not in {"OUT", "OUT_BY"}:
            continue
        try:
            deal_volume = float(deal.get("volume"))
            deal_commission = float(deal.get("commission"))
            deal_fee = float(deal.get("fee"))
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError("Comparable exit deal has invalid volume or costs.") from error
        if (
            not all(math.isfinite(value) for value in (deal_volume, deal_commission, deal_fee))
            or deal_volume <= 0
        ):
            raise ValueError("Comparable exit deal has invalid volume or costs.")
        exit_cost_rates.append(max(0.0, -(deal_commission + deal_fee)) / deal_volume)

    estimate_source = "EXPLICIT_VERIFIED_COST_SCHEDULE" if estimated_exit_costs is not None else None
    estimate_samples = 0
    if estimated_exit_costs is None and len(exit_cost_rates) >= 3:
        ordered_rates = sorted(exit_cost_rates)
        middle = len(ordered_rates) // 2
        median_rate = (
            ordered_rates[middle] if len(ordered_rates) % 2
            else (ordered_rates[middle - 1] + ordered_rates[middle]) / 2.0
        )
        estimated_exit_costs = median_rate * position_volume
        estimate_source = "MEDIAN_OF_THREE_OR_MORE_SESSION_EXIT_DEALS"
        estimate_samples = len(exit_cost_rates)

    booked_net = floating_profit + floating_swap + realised_profit + booked_swap + commission + fees
    verified = estimated_exit_costs is not None
    net_profit = booked_net - estimated_exit_costs if verified else None
    return {
        "session_id": session_id,
        "position_identifier": position_identifier,
        "position_ticket": str(position.get("ticket") or ""),
        "symbol": position.get("symbol"),
        "direction": position.get("direction"),
        "volume": position_volume,
        "floating_profit": round(floating_profit, 8),
        "floating_swap": round(floating_swap, 8),
        "realised_deal_profit": round(realised_profit, 8),
        "deal_swap": round(booked_swap, 8),
        "commission": round(commission, 8),
        "fees": round(fees, 8),
        "booked_net_profit": round(booked_net, 8),
        "estimated_exit_costs": (
            round(estimated_exit_costs, 8) if estimated_exit_costs is not None else None
        ),
        "current_net_profit": round(net_profit, 8) if net_profit is not None else None,
        "net_profit_verified": verified,
        "exit_cost_estimate_source": estimate_source,
        "exit_cost_estimate_sample_count": estimate_samples,
        "matched_deal_count": matched_deals,
        "deal_history_complete": True,
        "ownership_verified": True,
    }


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

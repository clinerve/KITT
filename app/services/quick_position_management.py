"""Durable, broker-verified per-position Quick management and exit coordination.

Only session-owned positions on the authenticated broker account bound to the LIVE workspace are managed.
Position P/L and attributable costs are reconstructed from complete MT5
position/deal telemetry before the decision engine can run.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

from app.db.database import get_connection
from app.live.bridge import get_bridge_deal_history, get_bridge_status
from app.services.quick_exit_coordinator import evaluate_quick_position_exit
from app.services.quick_position_targets import select_quick_target_tier
from app.services.quick_session_ownership import (
    get_quick_session_ownership, identify_session_positions,
    initialise_quick_ownership_schema,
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
    heartbeat_age = bridge.get("heartbeat_age_seconds")
    if (
        bridge.get("connected") is not True
        or bridge.get("authenticated") is not True
        or bridge.get("account_snapshot_usable") is not True
        or bridge.get("positions_snapshot_present") is not True
        or bridge.get("positions_truncated") is not False
        or bridge.get("account_trade_mode") not in {"DEMO", "REAL"}
        or isinstance(heartbeat_age, bool)
        or not isinstance(heartbeat_age, (int, float))
        or not math.isfinite(float(heartbeat_age))
        or float(heartbeat_age) > 20.0
    ):
        raise ValueError("A fresh authenticated complete MT5 broker position snapshot with a supported account mode is required.")
    owned_positions = identify_session_positions(session_id, bridge)["owned_positions"]
    position = next(
        (item for item in owned_positions
         if str(item.get("position_id") or "") == position_identifier),
        None,
    )
    if position is None:
        raise ValueError("The position is not owned by this Quick session in the latest MT5 snapshot.")
    instrument = next(
        (item for item in bridge.get("instruments", [])
         if isinstance(item, dict) and item.get("symbol") == position.get("symbol")),
        None,
    )
    if not isinstance(instrument, dict) or instrument.get("quote_usable") is not True:
        raise ValueError("A fresh executable quote is required for per-position net P/L management.")

    started = datetime.fromisoformat(str(session["started_at"]).replace("Z", "+00:00"))
    if started.tzinfo is None or started.utcoffset() is None:
        raise ValueError("Quick session start time is missing its timezone.")
    started_msc = int(started.timestamp() * 1000)
    history = get_bridge_deal_history(ownership["profile_id"], limit=10000)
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

    audit_lookback = history.get("deal_history_audit_lookback_hours", 0)
    audit_complete = (
        history.get("deal_history_audit_truncated") is False
        and isinstance(audit_lookback, int)
        and not isinstance(audit_lookback, bool)
        and audit_lookback >= 2160
    )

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

    initialise_quick_ownership_schema()
    with get_connection() as db:
        historical_owners = db.execute("""
            SELECT session_id, profile_id, broker, broker_account_id, server_name,
                   magic_number, comment_tag
            FROM quick_session_execution_ownership
            WHERE profile_id=? AND broker=? AND broker_account_id=?
              AND lower(server_name)=lower(?)
        """, (
            ownership["profile_id"], ownership["broker"],
            ownership["broker_account_id"], ownership["server_name"],
        )).fetchall()
    owners_by_session = {row["session_id"]: dict(row) for row in historical_owners}
    owners_by_session[session_id] = ownership
    owners = list(owners_by_session.values())

    realised_profit = 0.0
    booked_swap = 0.0
    commission = 0.0
    fees = 0.0
    matched_deals = 0
    calibration_deals: list[dict[str, Any]] = []
    # Closing-deal direction is opposite the original position direction.
    exit_deal_direction = "SELL" if position.get("direction") == "BUY" else "BUY"
    seen_tickets: set[str] = set()
    for deal in deals:
        if not isinstance(deal, dict):
            raise ValueError("MT5 deal history contains a malformed deal.")
        ticket = str(deal.get("ticket") or "")
        if not ticket or ticket in seen_tickets:
            raise ValueError("MT5 deal history contains a missing or duplicate deal ticket.")
        seen_tickets.add(ticket)

        matching_owner = None
        for candidate_owner in owners:
            magic_match = deal.get("magic") == candidate_owner["magic_number"]
            deal_comment = str(deal.get("comment") or "")
            comment_tag = str(candidate_owner["comment_tag"])
            comment_match = (
                deal_comment == comment_tag
                or deal_comment.startswith(comment_tag + ":")
            )
            if magic_match != comment_match:
                raise ValueError("A broker deal partially matches a Quick session ownership tag; cost attribution is blocked.")
            if magic_match and comment_match:
                if matching_owner is not None:
                    raise ValueError("A broker deal ambiguously matches multiple Quick session ownership tags.")
                matching_owner = candidate_owner
        if matching_owner is None:
            # Once the authenticated 90-day broker audit is complete, other
            # account trades are valid commission/fee calibration evidence for
            # the same broker symbol and closing transaction side. They are
            # never attributed to this Quick position's realised P/L.
            if (
                audit_complete
                and deal.get("symbol") == position.get("symbol")
                and deal.get("direction") == exit_deal_direction
                and deal.get("entry") in {"OUT", "OUT_BY"}
            ):
                deal_time = deal.get("time_msc")
                if isinstance(deal_time, bool) or not isinstance(deal_time, int) or deal_time <= 0:
                    raise ValueError("Audited broker exit deal has an invalid timestamp.")
                calibration_deals.append(deal)
            continue

        deal_time = deal.get("time_msc")
        if isinstance(deal_time, bool) or not isinstance(deal_time, int) or deal_time <= 0:
            raise ValueError("Quick-owned deal has an invalid timestamp.")
        try:
            profit, deal_commission, deal_swap, fee = (
                float(deal.get(key)) for key in ("profit", "commission", "swap", "fee")
            )
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError("Quick-owned deal contains invalid cost or P/L values.") from error
        if not all(math.isfinite(value) for value in (profit, deal_commission, deal_swap, fee)):
            raise ValueError("Quick-owned deal contains non-finite cost or P/L values.")
        if deal.get("entry") not in {"IN", "OUT", "INOUT", "OUT_BY"}:
            raise ValueError("Quick-owned deal has an unknown entry classification.")

        is_current_session = matching_owner["session_id"] == session_id
        if is_current_session:
            if deal_time < started_msc:
                raise ValueError("Current-session deal predates the Quick session start.")
            calibration_deals.append(deal)
            if str(deal.get("position_id") or "") != position_identifier:
                continue
            if deal.get("symbol") != position.get("symbol"):
                raise ValueError("Position-linked deal symbol differs from the open MT5 position.")
            realised_profit += profit
            booked_swap += deal_swap
            commission += deal_commission
            fees += fee
            matched_deals += 1
        elif audit_complete:
            # Older Quick sessions are usable for cost calibration only after
            # the bridge's complete 90-day audit lane has finished.
            calibration_deals.append(deal)

    if matched_deals == 0:
        raise ValueError("No complete position-linked deal history is available for this open position.")
    # MT5 records a closing deal using the transaction side: SELL closes
    # a BUY position and BUY closes a SELL position.
    exit_cost_rates: list[float] = []
    for deal in calibration_deals:
        if (
            deal.get("symbol") != position.get("symbol")
            or deal.get("direction") != exit_deal_direction
            or deal.get("entry") not in {"OUT", "OUT_BY"}
        ):
            continue
        try:
            deal_volume = float(deal.get("volume"))
            deal_commission = float(deal.get("commission"))
            deal_fee = float(deal.get("fee"))
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError("Comparable Quick exit deal has invalid volume or costs.") from error
        if (
            not all(math.isfinite(value) for value in (deal_volume, deal_commission, deal_fee))
            or deal_volume <= 0
        ):
            raise ValueError("Comparable Quick exit deal has invalid volume or costs.")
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
        estimate_source = (
            "MEDIAN_OF_THREE_OR_MORE_AUDITED_BROKER_EXIT_DEALS"
            if audit_complete and any(
                deal.get("entry") in {"OUT", "OUT_BY"}
                and deal.get("symbol") == position.get("symbol")
                and deal.get("direction") == exit_deal_direction
                and str(deal.get("comment") or "") != ownership["comment_tag"]
                and not str(deal.get("comment") or "").startswith(ownership["comment_tag"] + ":")
                for deal in calibration_deals
            )
            else "MEDIAN_OF_THREE_OR_MORE_SESSION_EXIT_DEALS"
        )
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
    selected_tier: str | None = None,
    runner_evidence: dict[str, Any] | None = None,
    protective_stop_triggered: bool = False,
    session_target_reached: bool = False,
    session_deadline_reached: bool = False,
    now: str,
) -> dict[str, Any]:
    """Atomically persist an MT5-verified position net-profit peak and exit decision.

    Net P/L is derived internally from the authenticated position snapshot and
    complete position-linked deal history. Callers cannot assert verification
    or inject an arbitrary profit value.
    """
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
    attribution = get_verified_quick_position_net_profit(
        session_id, position_identifier,
    )
    if attribution.get("net_profit_verified") is not True or attribution.get("current_net_profit") is None:
        raise ValueError("A verified remaining-exit-cost estimate is required before position management.")
    current_net_profit = float(attribution["current_net_profit"])
    if not math.isfinite(current_net_profit):
        raise ValueError("Verified position net profit is not finite.")
    if (
        attribution.get("position_ticket") != position_ticket
        or attribution.get("symbol") != symbol
        or attribution.get("direction") != direction
        or not math.isclose(float(attribution.get("volume") or 0), float(volume), rel_tol=0, abs_tol=1e-9)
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

        effective_tier = selected_tier or (
            existing["selected_tier"] if existing is not None else None
        )
        decision = evaluate_quick_position_exit(
            current_net_profit=float(current_net_profit),
            peak_net_profit=prior_peak,
            equity_reference=float(equity),
            selected_tier=effective_tier,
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
                selected_tier=COALESCE(excluded.selected_tier, quick_position_management_state.selected_tier),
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
    result["net_profit_attribution"] = attribution
    result["ownership_verified"] = True
    result["broker_command_queued"] = False
    return result



def process_quick_session_position_exits(
    session_id: str,
    *,
    opportunity: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Evaluate each verified Quick-owned broker position and queue at most one close.

    A/B/C/D selection uses only current Quick intrabar action evidence that
    matches the held position side. The optional trail is evaluated only when
    complete deal history and a data-derived exit-cost estimate are available.
    The existing account-bound, idempotent MT5 command queue remains the sole
    execution path.
    """
    from app.live.execution_commands import (
        BROKER_COMMANDS_ENABLED, queue_demo_position_management,
    )

    session = get_quick_session(session_id)
    if (
        session is None
        or session.get("execution_mode") != "BROKER_EXECUTION"
        or session.get("status") != "RUNNING"
    ):
        return {"status": "not_running", "positions_considered": 0, "decisions": [], "close_commands": []}
    ownership = get_quick_session_ownership(session_id)
    if ownership is None:
        raise ValueError("A persisted Quick broker ownership binding is required.")
    bridge = get_bridge_status(ownership["profile_id"])
    heartbeat_age = bridge.get("heartbeat_age_seconds")
    if (
        bridge.get("connected") is not True
        or bridge.get("authenticated") is not True
        or bridge.get("account_snapshot_usable") is not True
        or bridge.get("positions_snapshot_present") is not True
        or bridge.get("positions_truncated") is not False
        or bridge.get("account_trade_mode") not in {"DEMO", "REAL"}
        or isinstance(heartbeat_age, bool)
        or not isinstance(heartbeat_age, (int, float))
        or not math.isfinite(float(heartbeat_age))
        or float(heartbeat_age) > 20.0
    ):
        raise ValueError("A fresh authenticated complete MT5 broker snapshot with a supported account mode is required for Quick position management.")
    owned_positions = identify_session_positions(session_id, bridge)["owned_positions"]

    strategy_action = opportunity.get("strategy_action") if isinstance(opportunity, dict) else None
    action_evidence = (
        strategy_action.get("evidence")
        if isinstance(strategy_action, dict) and isinstance(strategy_action.get("evidence"), dict)
        else None
    )
    action_direction = (
        str(strategy_action.get("action") or opportunity.get("direction") or "").upper()
        if isinstance(strategy_action, dict) and isinstance(opportunity, dict)
        else str(opportunity.get("direction") or "").upper()
        if isinstance(opportunity, dict) else ""
    )
    observed_at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    decisions: list[dict[str, Any]] = []
    close_commands: list[dict[str, Any]] = []
    blocked: list[dict[str, str]] = []

    for position in owned_positions:
        position_id = str(position.get("position_id") or "")
        ticket = str(position.get("ticket") or "")
        symbol = str(position.get("symbol") or "")
        direction = str(position.get("direction") or "").upper()
        try:
            volume = float(position.get("volume"))
            entry_price = float(position.get("price_open"))
            current_price = float(position.get("price_current"))
            stop_loss = float(position.get("stop_loss") or 0)
        except (TypeError, ValueError, OverflowError):
            blocked.append({"position_identifier": position_id, "reason": "INVALID_POSITION_PRICE_OR_VOLUME"})
            continue
        if (
            not position_id.isdigit() or not ticket.isdigit()
            or not all(math.isfinite(value) for value in (volume, entry_price, current_price, stop_loss))
            or volume <= 0 or entry_price <= 0 or current_price <= 0 or stop_loss < 0
        ):
            blocked.append({"position_identifier": position_id, "reason": "INVALID_POSITION_IDENTITY_OR_MARKET_DATA"})
            continue

        evidence = None
        selected_tier = None
        if action_evidence is not None and action_direction == direction:
            evidence = dict(action_evidence)
            try:
                selected_tier = select_quick_target_tier(
                    direction=direction, evidence=evidence,
                )
            except ValueError:
                evidence = None

        # A valid stop on the loss side is not sufficient to authorize a D-tier
        # runner. Require the broker-reported stop to have crossed the actual
        # position entry, locking positive gross price movement first.
        protective_stop_confirmed = bool(
            stop_loss > 0
            and (
                (direction == "BUY" and stop_loss > entry_price)
                or (direction == "SELL" and stop_loss < entry_price)
            )
        )
        if evidence is not None:
            evidence["protective_stop_confirmed"] = protective_stop_confirmed
        protective_stop_triggered = bool(
            stop_loss > 0
            and (
                (direction == "BUY" and current_price <= stop_loss)
                or (direction == "SELL" and current_price >= stop_loss)
            )
        )

        try:
            state = record_quick_position_observation(
                session_id,
                position_identifier=position_id,
                position_ticket=ticket,
                symbol=symbol,
                direction=direction,
                volume=volume,
                selected_tier=selected_tier,
                runner_evidence=evidence,
                protective_stop_triggered=protective_stop_triggered,
                now=observed_at,
            )
        except (ValueError, TypeError, OverflowError) as error:
            blocked.append({
                "position_identifier": position_id,
                "reason": str(error)[:240],
            })
            continue

        decision = state["decision"]
        item = {
            "position_identifier": position_id,
            "position_ticket": ticket,
            "symbol": symbol,
            "direction": direction,
            "decision": decision["decision"],
            "reason": decision["reason"],
            "selected_tier": decision["selected_tier"],
            "net_profit": decision["current_net_profit"],
            "peak_net_profit": decision["peak_net_profit"],
            "trailing_enabled": decision["trailing_enabled"],
            "exit_cost_estimate_source": state["net_profit_attribution"]["exit_cost_estimate_source"],
            "exit_cost_estimate_sample_count": state["net_profit_attribution"]["exit_cost_estimate_sample_count"],
            "broker_command_queued": False,
        }
        if decision["decision"] == "CLOSE":
            if not BROKER_COMMANDS_ENABLED:
                item["execution_status"] = "blocked_broker_commands_disabled"
            else:
                try:
                    command = queue_demo_position_management(
                        ownership["profile_id"],
                        action="CLOSE",
                        position_ticket=ticket,
                        position_identifier=position_id,
                        close_volume=volume,
                        owner_magic=int(ownership["magic_number"]),
                        owner_comment=str(position.get("comment") or ""),
                        owner_strategy="QUICK",
                    )
                    close_commands.append(command)
                    item["broker_command_queued"] = True
                    item["execution_status"] = command.get("state", "UNKNOWN")
                    item["command_id"] = command.get("command_id")
                except ValueError as error:
                    item["execution_status"] = "blocked"
                    item["execution_error"] = str(error)[:240]
                    blocked.append({
                        "position_identifier": position_id,
                        "reason": str(error)[:240],
                    })
        else:
            item["execution_status"] = "hold"
        decisions.append(item)

    return {
        "status": "blocked" if blocked else "evaluated",
        "session_id": session_id,
        "positions_considered": len(owned_positions),
        "decisions": decisions,
        "close_commands": close_commands,
        "blocked_positions": blocked,
        "account_mode": bridge.get("account_trade_mode", "UNKNOWN"),
        "broker_connected_workspace": "LIVE",
        "broker_position_management_enabled": bool(BROKER_COMMANDS_ENABLED),
        "position_closure_enabled": bool(BROKER_COMMANDS_ENABLED),
        "order_submission_enabled": False,
    }


def list_quick_position_management_state(session_id: str) -> list[dict[str, Any]]:
    initialise_quick_position_state_schema()
    with get_connection() as db:
        rows = db.execute("""
            SELECT * FROM quick_position_management_state
            WHERE session_id=? ORDER BY first_seen_at, position_identifier
        """, (session_id,)).fetchall()
    return [dict(row) for row in rows]

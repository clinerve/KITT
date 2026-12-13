"""Single fail-closed entry-readiness assessment for the Market Director.

Market-session status, broker quotes, complete account/position telemetry and
fresh closed M1 candles are independent requirements. A closed market with no
new candles is a normal state, not a feed failure; it simply cannot authorize
new entries.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.services.market_data import get_market_data
from app.services.market_sessions import (
    build_market_session_policy,
    get_market_session_from_bridge,
    get_market_recovery_evidence,
)
from app.services.setup_engine import market_data_freshness


def assess_market_entry_readiness(
    symbol: str,
    bridge_snapshot: dict[str, Any],
    *,
    direction: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    canonical = str(symbol or "").strip().upper()
    session = get_market_session_from_bridge(canonical, bridge_snapshot, now=now)
    instrument = next(
        (item for item in bridge_snapshot.get("instruments", [])
         if isinstance(item, dict) and item.get("symbol") == canonical),
        {},
    )
    quotes_fresh = (
        instrument.get("quote_fresh") is True
        and instrument.get("quote_usable") is True
    )
    session_snapshot = next(
        (item for item in bridge_snapshot.get("market_sessions", [])
         if isinstance(item, dict) and item.get("symbol") == canonical),
        {},
    )
    symbol_trade_mode = session_snapshot.get("symbol_trade_mode")
    if symbol_trade_mode is None:
        symbol_trade_mode = instrument.get("trade_mode")
    normalized_direction = str(direction or "").strip().upper()
    direction_allowed = not (
        (symbol_trade_mode == 1 and normalized_direction in {"SELL", "SHORT"})
        or (symbol_trade_mode == 2 and normalized_direction in {"BUY", "LONG"})
    )
    symbol_entry_allowed = (
        isinstance(symbol_trade_mode, int)
        and not isinstance(symbol_trade_mode, bool)
        and symbol_trade_mode in {1, 2, 4}
        and direction_allowed
    )
    positions_reconciled = (
        bridge_snapshot.get("connected") is True
        and bridge_snapshot.get("authenticated") is True
        and bridge_snapshot.get("account_snapshot_usable") is True
        and bridge_snapshot.get("positions_truncated") is False
    )
    broker = str(bridge_snapshot.get("broker") or "").strip().lower()
    account_id = str(bridge_snapshot.get("account_id") or "").strip()
    candle_source = f"mt5_ea:{broker}:{account_id}" if broker and account_id else ""
    market_data_error = None
    try:
        candles = (
            get_market_data(
                symbol=canonical, timeframe="M1", limit=1,
                closed_only=True, source=candle_source,
            )
            if candle_source else []
        )
        freshness = (
            market_data_freshness(candles[-1].get("timestamp"), "M1")
            if candles else {"status": "no_data", "reason": "NO_CLOSED_M1_CANDLE"}
        )
    except Exception as error:
        # Storage/feed faults never authorize entries and should not crash the
        # authenticated telemetry or recovery diagnostics path.
        candles = []
        freshness = {"status": "unavailable", "reason": "MARKET_DATA_READ_FAILED"}
        market_data_error = type(error).__name__
    candles_fresh = freshness.get("status") == "fresh"
    market_open = session.get("state") == "OPEN"
    policy = build_market_session_policy(
        session,
        # Closed/disconnected sessions do not generate expected quote or
        # candle updates. Their market state blocks entries without creating
        # misleading stale-feed blockers; freshness is required again on OPEN.
        quotes_fresh=quotes_fresh if market_open else True,
        positions_reconciled=positions_reconciled,
        candles_fresh=candles_fresh if market_open else True,
    )
    profile_id = str(bridge_snapshot.get("profile_id") or "").strip()
    recovery_lookup_error = None
    try:
        recovery_result = (
            get_market_recovery_evidence(profile_id, canonical)
            if profile_id else {"items": []}
        )
    except Exception as error:
        recovery_result = {"items": []}
        recovery_lookup_error = type(error).__name__
    recovery_items = recovery_result.get("items", [])
    recovery = recovery_items[-1].get("evidence", {}) if recovery_items else {}
    checked_at = recovery.get("checked_at")
    recovery_fresh = False
    if isinstance(checked_at, str):
        try:
            recovery_time = datetime.fromisoformat(checked_at.replace("Z", "+00:00"))
            if recovery_time.tzinfo is not None:
                current_time = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
                recovery_age = (
                    current_time - recovery_time.astimezone(timezone.utc)
                ).total_seconds()
                recovery_fresh = -5 <= recovery_age <= 90
        except (TypeError, ValueError, OverflowError):
            recovery_fresh = False
    recovery_binding_matches = (
        recovery.get("broker") == bridge_snapshot.get("broker")
        and str(recovery.get("account_id") or "") == str(bridge_snapshot.get("account_id") or "")
        and recovery.get("account_trade_mode") == bridge_snapshot.get("account_trade_mode")
        and str(recovery.get("server") or "").casefold()
        == str(bridge_snapshot.get("server") or "").casefold()
        and recovery.get("bridge_last_seen_at") == bridge_snapshot.get("last_seen_at")
    )
    recovery_ready = (
        recovery_fresh
        and recovery_binding_matches
        and recovery.get("resume_ready") is True
        and recovery.get("new_positions_allowed") is True
        and recovery.get("market_state") == "OPEN"
    )
    if not recovery_ready:
        policy["resume_blockers"].append("FRESH_MARKET_RECOVERY_EVIDENCE_REQUIRED")
        policy["resume_ready"] = False
    demo_account_ready = bridge_snapshot.get("account_trade_mode") == "DEMO"
    if not symbol_entry_allowed:
        policy["resume_blockers"].append("BROKER_SYMBOL_NOT_ACCEPTING_NEW_ENTRIES")
        policy["resume_ready"] = False
    if not demo_account_ready:
        policy["resume_blockers"].append("DEMO_ACCOUNT_REQUIRED_FOR_BROKER_ENTRY")
        policy["resume_ready"] = False
    return {
        "symbol": canonical,
        "ready": (
            policy["allow_new_positions"] is True
            and recovery_ready
            and symbol_entry_allowed
            and demo_account_ready
        ),
        "market_session": session,
        "quote_fresh": quotes_fresh,
        "symbol_trade_mode": symbol_trade_mode,
        "symbol_entry_allowed": symbol_entry_allowed,
        "demo_account_ready": demo_account_ready,
        "positions_reconciled": positions_reconciled,
        "candle_freshness": freshness,
        "market_data_error": market_data_error,
        "policy": policy,
        "market_recovery_evidence": {
            "fresh": recovery_fresh,
            "binding_matches": recovery_binding_matches,
            "ready": recovery_ready,
            "checked_at": checked_at,
            "lookup_error": recovery_lookup_error,
        },
        "order_submission_enabled": False,
    }

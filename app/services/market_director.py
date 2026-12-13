"""Single fail-closed entry-readiness assessment for the Market Director.

Market-session status, broker quotes, complete account/position telemetry and
fresh closed M1 candles are independent requirements. A closed market with no
new candles is a normal state, not a feed failure; it simply cannot authorize
new entries.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.market_data import get_market_data
from app.services.market_sessions import (
    build_market_session_policy,
    get_market_session_from_bridge,
)
from app.services.setup_engine import market_data_freshness


def assess_market_entry_readiness(
    symbol: str,
    bridge_snapshot: dict[str, Any],
    *,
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
    positions_reconciled = (
        bridge_snapshot.get("connected") is True
        and bridge_snapshot.get("authenticated") is True
        and bridge_snapshot.get("account_snapshot_usable") is True
        and bridge_snapshot.get("positions_truncated") is False
    )
    broker = str(bridge_snapshot.get("broker") or "").strip().lower()
    account_id = str(bridge_snapshot.get("account_id") or "").strip()
    candle_source = f"mt5_ea:{broker}:{account_id}" if broker and account_id else ""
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
    candles_fresh = freshness.get("status") == "fresh"
    policy = build_market_session_policy(
        session,
        quotes_fresh=quotes_fresh,
        positions_reconciled=positions_reconciled,
        candles_fresh=candles_fresh,
    )
    return {
        "symbol": canonical,
        "ready": policy["allow_new_positions"] is True,
        "market_session": session,
        "quote_fresh": quotes_fresh,
        "positions_reconciled": positions_reconciled,
        "candle_freshness": freshness,
        "policy": policy,
        "order_submission_enabled": False,
    }

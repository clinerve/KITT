"""Account-bound Quick intrabar price-action pipeline.

Quick consumes live MT5 quotes plus M1/M5/M15 trend context. It deliberately
does not import Long Trading's setup engine or candle-freshness validator.
"""
from __future__ import annotations

from typing import Any

from app.live.accounts import get_profile_broker
from app.live.bridge import get_bridge_status
from app.live.signal_delivery import publish_approved_signal
from app.services.market_data import get_market_data
from app.services.market_sessions import get_market_session_from_bridge
from app.services.quick_opportunity_engine import scan_quick_opportunity


def scan_and_publish_quick_opportunity(
    profile_id: str, *, symbol: str = "XAUUSD"
) -> dict[str, Any]:
    """Evaluate one live Quick price action and publish it under Quick ownership."""
    if symbol != "XAUUSD":
        return {"status": "held", "reason": "QUICK_SYMBOL_FOCUS_XAUUSD"}
    binding = get_profile_broker(profile_id)
    bridge = get_bridge_status(profile_id)
    if (
        bridge.get("connected") is not True
        or bridge.get("authenticated") is not True
        or bridge.get("account_snapshot_usable") is not True
        or bridge.get("positions_truncated") is not False
        or bridge.get("broker") != binding.get("broker")
        or str(bridge.get("account_id") or "") != str(binding.get("account_id") or "")
        or str(bridge.get("server") or "").casefold()
           != str(binding.get("server_name") or "").casefold()
    ):
        return {"status": "held", "reason": "AUTHENTICATED_COMPLETE_MT5_SNAPSHOT_REQUIRED"}

    source = f"mt5_ea:{str(binding['broker']).lower()}:{binding['account_id']}"
    instrument = next(
        (item for item in bridge.get("instruments", [])
         if isinstance(item, dict) and item.get("symbol") == symbol),
        None,
    )
    if not isinstance(instrument, dict) or instrument.get("quote_usable") is not True:
        return {"status": "held", "reason": "FRESH_MT5_EXECUTABLE_QUOTE_REQUIRED"}
    market_session = get_market_session_from_bridge(symbol, bridge)
    if market_session.get("state") != "OPEN":
        return {
            "status": "held", "reason": "BROKER_MARKET_SESSION_NOT_OPEN",
            "market_session": market_session,
        }

    # Closed candles provide trend context only. Current intrabar M1 movement
    # comes from the independently refreshed signed MT5 quote (1-second lane).
    candles = {
        timeframe: get_market_data(
            symbol=symbol, timeframe=timeframe, limit=80,
            closed_only=True, source=source,
        )
        for timeframe in ("M1", "M5", "M15")
    }
    if any(len(rows) < 20 for rows in candles.values()):
        return {
            "status": "held", "reason": "TREND_CONTEXT_NOT_YET_AVAILABLE",
            "candle_counts": {key: len(value) for key, value in candles.items()},
        }

    candidate = scan_quick_opportunity(
        symbol=symbol,
        m1_candles=candles["M1"],
        m5_candles=candles["M5"],
        m15_candles=candles["M15"],
        bid=float(instrument["bid"]),
        ask=float(instrument["ask"]),
        tick_time_msc=int(instrument["tick_time_msc"]),
        point=float(instrument["point"]),
        source=source,
        current_m1_candle=instrument.get("current_m1_candle"),
    )
    if candidate.get("status") != "candidate":
        return candidate

    signal = candidate["signal"]
    published = publish_approved_signal(
        profile_id, signal, risk_assessment=candidate["risk_assessment"],
        approval_ref=f"quick-intrabar-action:{signal['id']}",
        owner_strategy="QUICK",
    )
    return {
        "status": "published",
        "signal_id": published["signal_id"],
        "owner_strategy": published["owner_strategy"],
        "strategy": signal["strategy_name"],
        "strategy_version": signal["strategy_version"],
        "direction": signal["direction"],
        "symbol": signal["symbol"],
        "score": signal["score"],
        "execution_timing": candidate["strategy_action"]["execution_timing"],
        "strategy_action": candidate["strategy_action"],
        "expires_at": signal["expires_at"],
    }

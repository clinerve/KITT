"""Account-bound independent Quick opportunity pipeline.

Research/Long setup generation is intentionally not imported or called here.
"""
from __future__ import annotations

from typing import Any

from app.live.accounts import get_profile_broker
from app.live.bridge import get_bridge_status
from app.live.signal_delivery import publish_approved_signal
from app.services.market_data import get_market_data
from app.services.market_sessions import get_market_session_from_bridge
from app.services.quick_opportunity_engine import scan_quick_opportunity
from app.services.setup_engine import market_data_freshness


def scan_and_publish_quick_opportunity(
    profile_id: str, *, symbol: str = "XAUUSD"
) -> dict[str, Any]:
    """Generate and publish one independently evaluated Quick M1 opportunity."""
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
        return {"status": "held", "reason": "FRESH_MT5_QUOTE_REQUIRED"}
    market_session = get_market_session_from_bridge(symbol, bridge)
    if market_session.get("state") != "OPEN":
        return {
            "status": "held", "reason": "BROKER_MARKET_SESSION_NOT_OPEN",
            "market_session": market_session,
        }
    m1 = get_market_data(
        symbol=symbol, timeframe="M1", limit=160, closed_only=True, source=source,
    )
    m5 = get_market_data(
        symbol=symbol, timeframe="M5", limit=160, closed_only=True, source=source,
    )
    if len(m1) < 30 or len(m5) < 30:
        return {
            "status": "held", "reason": "INSUFFICIENT_CLOSED_CANDLE_HISTORY",
            "m1_count": len(m1), "m5_count": len(m5),
        }
    m1_freshness = market_data_freshness(m1[-1].get("timestamp"), "M1")
    m5_freshness = market_data_freshness(m5[-1].get("timestamp"), "M5")
    if m1_freshness.get("status") != "fresh" or m5_freshness.get("status") != "fresh":
        return {
            "status": "held", "reason": "CANDLE_FEED_NOT_FRESH",
            "m1_freshness": m1_freshness, "m5_freshness": m5_freshness,
        }
    candidate = scan_quick_opportunity(
        symbol=symbol, m1_candles=m1, m5_candles=m5,
        bid=float(instrument["bid"]), ask=float(instrument["ask"]),
        tick_time_msc=int(instrument["tick_time_msc"]),
        point=float(instrument["point"]), source=source,
    )
    if candidate.get("status") != "candidate":
        return candidate
    setup = candidate["setup"]
    published = publish_approved_signal(
        profile_id, setup, risk_assessment=candidate["risk_assessment"],
        approval_ref=f"quick-price-action:{setup['id']}",
        owner_strategy="QUICK",
    )
    return {
        "status": "published", "signal_id": published["signal_id"],
        "owner_strategy": published["owner_strategy"],
        "strategy": setup["strategy_name"], "strategy_version": setup["strategy_version"],
        "direction": setup["direction"], "symbol": setup["symbol"],
        "score": setup["score"], "reward_risk": candidate["risk_assessment"]["reward_risk"],
        "expires_at": setup["expires_at"],
    }

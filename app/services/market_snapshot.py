
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.services.data_quality import inspect_candles
from app.services.feed_monitor import get_latest_feed_status
from app.services.market_data import get_market_data
from app.live.bridge import get_bridge_status


SUPPORTED_SYMBOLS = {"EURUSD", "XAUUSD"}

TIMEFRAME_SECONDS = {
    "M1": 60,
    "M5": 300,
    "M15": 900,
    "M30": 1800,
    "H1": 3600,
    "H4": 14400,
    "D1": 86400,
    "W1": 604800,
}


def _parse_timestamp(value: Any) -> datetime | None:
    if not value:
        return None

    try:
        parsed = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
    except (TypeError, ValueError):
        return None

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)

    return parsed.astimezone(timezone.utc)


def _age_seconds(value: Any) -> int | None:
    timestamp = _parse_timestamp(value)

    if timestamp is None:
        return None

    return max(
        0,
        int(
            (
                datetime.now(timezone.utc) - timestamp
            ).total_seconds()
        ),
    )


def _latest_source(candles: list[dict]) -> str | None:
    if not candles:
        return None

    return candles[-1].get("source")


def _paired_live_quote(source: str | None, symbol: str) -> dict[str, Any] | None:
    """Return only the quote from the currently paired bridge matching this exact source."""
    if not source or not source.startswith("mt5_ea:"):
        return None
    try:
        bridge = get_bridge_status("default")
    except Exception:
        return None
    expected_source = (
        f"mt5_ea:{str(bridge.get('broker') or '').lower()}:{bridge.get('account_id')}"
        if bridge.get("broker") and bridge.get("account_id") else None
    )
    if not expected_source or source != expected_source:
        return None
    instrument = next(
        (item for item in bridge.get("instruments", []) if item.get("symbol") == symbol),
        None,
    )
    if not instrument:
        return None
    bid = instrument.get("bid")
    ask = instrument.get("ask")
    point = instrument.get("point")
    tick_time_msc = instrument.get("tick_time_msc")
    if (
        not isinstance(bid, (int, float)) or isinstance(bid, bool)
        or not isinstance(ask, (int, float)) or isinstance(ask, bool)
        or bid <= 0 or ask < bid
    ):
        return None
    connected = bridge.get("connected") is True
    fresh = instrument.get("quote_fresh") is True
    return {
        "bid": bid,
        "ask": ask,
        "spread": ask - bid,
        "spread_points": (
            (ask - bid) / point
            if isinstance(point, (int, float)) and not isinstance(point, bool) and point > 0
            else None
        ),
        "tick_time_msc": tick_time_msc,
        "quote_age_seconds": instrument.get("quote_age_seconds"),
        "quote_fresh": fresh,
        "quote_usable": bool(connected and fresh and instrument.get("quote_usable") is True),
        "broker_symbol": instrument.get("broker_symbol"),
        "provider": "mt5_ea",
        "source": source,
        "availability": "live" if connected and fresh else "stale",
    }


def build_market_snapshot(
    symbol: str,
    timeframe: str,
    limit: int = 300,
    closed_only: bool = False,
    source: str | None = None,
    through_timestamp: str | None = None,
) -> dict:
    symbol = symbol.upper().strip()
    timeframe = timeframe.upper().strip()

    if symbol not in SUPPORTED_SYMBOLS:
        raise ValueError("Unsupported instrument.")

    if timeframe not in TIMEFRAME_SECONDS:
        raise ValueError("Unsupported timeframe.")

    limit = max(30, min(int(limit), 2000))

    # Legacy imports and retired external providers may remain for audit,
    # but are never eligible for current market intelligence. With no account
    # explicitly selected, inspect a bounded recent window and retain only
    # authenticated MT5 EA bridge rows.
    if source is not None and not str(source).startswith("mt5_ea:"):
        candles = []
    else:
        candles = get_market_data(
            symbol,
            timeframe,
            2000 if source is None else limit,
            closed_only=closed_only,
            source=source,
            through_timestamp=through_timestamp,
        )
        candles = [
            candle for candle in candles
            if str(candle.get("source") or "").startswith("mt5_ea:")
        ]
        candles = candles[-limit:]

    quality = inspect_candles(
        candles,
        timeframe,
    )

    feeds = get_latest_feed_status(
        symbol=symbol,
        timeframe=timeframe,
        provider="mt5_ea",
        source=source if source and source.startswith("mt5_ea:") else None,
    )

    latest_feed = feeds[0] if feeds else None
    latest_candle = candles[-1] if candles else None
    latest_closed_value = (
        latest_candle.get("is_closed") if latest_candle else None
    )
    latest_closed = (
        latest_closed_value in (True, 1, "1")
        if latest_closed_value is not None
        else None
    )

    candle_timestamp = (
        latest_candle.get("timestamp")
        if latest_candle
        else None
    )

    candle_age = _age_seconds(candle_timestamp)
    candle_threshold = TIMEFRAME_SECONDS[timeframe] * 3

    if not candles:
        snapshot_status = "unavailable"
    elif quality["status"] == "failed":
        snapshot_status = "invalid"
    elif candle_age is None:
        snapshot_status = "unknown"
    elif candle_age > candle_threshold:
        snapshot_status = "stale"
    else:
        snapshot_status = "available"

    provider_checked_at = (
        latest_feed.get("checked_at")
        if latest_feed
        else None
    )

    provider_age = _age_seconds(provider_checked_at)

    # Provider checks should be recent enough to be meaningful.
    # A minimum of five minutes avoids an unrealistically strict
    # threshold for very short candle timeframes.
    provider_threshold = max(
        300,
        TIMEFRAME_SECONDS[timeframe] * 2,
    )

    recorded_provider_status = (
        latest_feed.get("status")
        if latest_feed
        else "not_checked"
    )

    if not latest_feed:
        provider_status = "not_checked"
    elif recorded_provider_status == "failed":
        provider_status = "failed"
    elif provider_age is None:
        provider_status = "unknown"
    elif provider_age > provider_threshold:
        provider_status = "stale"
    elif recorded_provider_status in {"healthy", "warning"}:
        provider_status = recorded_provider_status
    else:
        provider_status = "unknown"

    latest_values = None

    if latest_candle:
        latest_values = {
            "timestamp": candle_timestamp,
            "open": latest_candle.get("open"),
            "high": latest_candle.get("high"),
            "low": latest_candle.get("low"),
            "close": latest_candle.get("close"),
            "volume": latest_candle.get("volume"),
            "source": latest_candle.get("source"),
            "is_closed": latest_closed,
            "classification": "candle_data",
        }

    return {
        "symbol": symbol,
        "timeframe": timeframe,

        "snapshot_status": snapshot_status,

        "provider_status": provider_status,
        "provider_recorded_status": recorded_provider_status,
        "provider": (
            latest_feed.get("provider")
            if latest_feed
            else None
        ),
        "provider_checked_at": provider_checked_at,
        "provider_age_seconds": provider_age,
        "provider_stale_threshold_seconds": provider_threshold,
        "provider_details": (latest_feed.get("details") or {} if latest_feed else {}),
        "provider_message": (
            latest_feed.get("message")
            if latest_feed
            else None
        ),

        "data_source": _latest_source(candles),
        "requested_source": source,
        "through_timestamp": through_timestamp,
        "source_isolated": source is not None,
        "market_data_authority": "MT5_ONLY",
        "non_mt5_sources_eligible": False,
        "candle_count": len(candles),
        "latest_candle": latest_values,
        "latest_candle_is_closed": latest_closed,
        "closed_candle_count": sum(c.get("is_closed") in (True, 1, "1") for c in candles),
        "closed_only_filter_applied": bool(closed_only),
        "latest_candle_age_seconds": candle_age,
        "stale_threshold_seconds": candle_threshold,

        "quality": quality,
        "data_integrity": {
            "quality_score": quality.get("quality_score", 0),
            "status": quality.get("status", "unknown"),
            "malformed_count": quality.get("malformed_count", 0),
            "duplicate_count": quality.get("duplicate_count", 0),
            "possible_gap_count": quality.get("possible_gap_count", 0),
            "source_count": quality.get("source_count", 0),
            "out_of_order": quality.get("out_of_order", False),
            "future_timestamp_count": quality.get("future_timestamp_count", 0),
            "warnings": quality.get("warnings", []),
            "errors": quality.get("errors", []),
        },

        # Quotes come only from the authenticated paired MT5 heartbeat.
        # Tick volume is the provider's latest candle volume, never an estimate.
        "quote": {
            **(_paired_live_quote(source, symbol) or {
                "bid": None,
                "ask": None,
                "spread": None,
                "spread_points": None,
                "tick_time_msc": None,
                "quote_age_seconds": None,
                "quote_fresh": False,
                "quote_usable": False,
                "broker_symbol": None,
                "provider": None,
                "source": None,
                "availability": "not_supplied",
            }),
            "tick_volume": (
                latest_candle.get("volume") if latest_candle else None
            ),
            "tick_volume_time": candle_timestamp,
            "order_book": None,
            "order_book_availability": "not_supplied_by_mt5_bridge",
        },

        "generated_at": datetime.now(
            timezone.utc
        ).isoformat(),
    }

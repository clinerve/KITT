
from __future__ import annotations

from app.services.demo_account import (
    list_demo_positions,
    mark_simulated_position,
    close_simulated_position,
)

from app.services.activity_log import record_activity


def evaluate_position(position, current_price: float):
    direction = position["direction"]

    stop = position.get("stop_loss")
    target = position.get("target_price")

    if direction == "BUY":
        if stop is not None and current_price <= stop:
            return "STOP_REFERENCE_REACHED"

        if target is not None and current_price >= target:
            return "TARGET_REFERENCE_REACHED"

    elif direction == "SELL":
        if stop is not None and current_price >= stop:
            return "STOP_REFERENCE_REACHED"

        if target is not None and current_price <= target:
            return "TARGET_REFERENCE_REACHED"

    return None


def monitor_account_positions(
    account_id: str,
    prices: dict[str, float],
):
    positions = list_demo_positions(account_id)

    results = []

    for position in positions:
        symbol = position["symbol"]

        if symbol not in prices:
            results.append({
                "position_id": position["id"],
                "status": "NO_PRICE",
                "message": "No hypothetical price supplied.",
            })
            continue

        price = float(prices[symbol])

        if price <= 0:
            results.append({
                "position_id": position["id"],
                "status": "INVALID_PRICE",
            })
            continue

        trigger = evaluate_position(
            position,
            price,
        )

        try:
            if trigger:
                result = close_simulated_position(
                    position["id"],
                    price,
                    trigger,
                )

                record_activity(
                    category="POSITION",
                    event="SIMULATED_POSITION_CLOSED",
                    severity="SUCCESS",
                    symbol=symbol,
                    reference_id=position["id"],
                    message=trigger,
                    details=result,
                )

                results.append({
                    "position_id": position["id"],
                    "status": "CLOSED",
                    "reason": trigger,
                    "result": result,
                })

            else:
                result = mark_simulated_position(
                    position["id"],
                    price,
                )

                results.append({
                    "position_id": position["id"],
                    "status": "MARKED",
                    "result": result,
                })

        except ValueError as error:
            results.append({
                "position_id": position["id"],
                "status": "ERROR",
                "message": str(error),
            })

    return {
        "account_id": account_id,
        "positions_checked": len(positions),
        "results": results,
    }



def monitor_current_demo_account_positions(source: str | None = None):
    """Mark/close virtual positions only from fresh, source-pinned M1 candle closes."""
    import math

    from app.services.demo_account import get_account
    from app.services.market_data import get_market_data
    from app.services.setup_engine import market_data_freshness

    account = get_account()
    if not account or not account.get("enabled"):
        return {
            "status": "no_active_demo_account",
            "positions_checked": 0,
            "results": [],
            "broker_orders_enabled": False,
        }

    positions = list_demo_positions(account["id"], "OPEN")
    if not positions:
        # A MANAGE_ONLY Auto Bot session must be settled after its final
        # position closes, even when the next monitor cycle starts flat.
        session_result = None
        session_error = None
        try:
            from app.services.auto_bot import evaluate_auto_bot_account_session
            session_result = evaluate_auto_bot_account_session(account["id"])
        except (ValueError, KeyError) as error:
            session_error = str(error)[:200]
        result = {
            "status": "no_open_positions",
            "account_id": account["id"],
            "positions_checked": 0,
            "results": [],
            "auto_bot_session": session_result,
            "broker_orders_enabled": False,
        }
        if session_error:
            result["auto_bot_session_error"] = session_error
        return result

    prices = {}
    feeds = {}
    for symbol in sorted({position["symbol"] for position in positions}):
        candles = get_market_data(symbol, "M1", 1, source=source)
        if not candles:
            feeds[symbol] = {"status": "feed_unavailable"}
            continue

        latest = candles[-1]
        freshness = market_data_freshness(latest.get("timestamp"), "M1")
        close = latest.get("close")
        try:
            close = float(close)
        except (TypeError, ValueError):
            close = None

        if freshness.get("status") != "fresh":
            feeds[symbol] = {
                "status": freshness.get("status", "stale_feed"),
                "age_seconds": freshness.get("age_seconds"),
            }
            continue
        if close is None or not math.isfinite(close) or close <= 0:
            feeds[symbol] = {"status": "invalid_price"}
            continue

        prices[symbol] = close
        feeds[symbol] = {
            "status": "fresh",
            "candle_timestamp": latest.get("timestamp"),
            "price_basis": "M1_CANDLE_CLOSE",
        }

    result = monitor_account_positions(account["id"], prices)
    try:
        from app.services.auto_bot import evaluate_auto_bot_account_session
        result["auto_bot_session"] = evaluate_auto_bot_account_session(account["id"])
    except (ValueError, KeyError) as error:
        result["auto_bot_session_error"] = str(error)[:200]
    result["status"] = (
        "monitored" if len(prices) == len(feeds) and prices
        else "partially_monitored" if prices
        else "blocked_by_market_data"
    )
    result["feeds"] = feeds
    result["price_basis"] = "FRESH_STORED_M1_CANDLE_CLOSE"
    result["market_data_source"] = source or "UNSPECIFIED"
    result["broker_orders_enabled"] = False
    return result

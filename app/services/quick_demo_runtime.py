"""Session-scoped virtual DEMO runtime for Quick Trading.

This module only opens/manages positions in KITT's internal SQLite simulation.
It never sends commands to an MT5 terminal or broker.
"""
from __future__ import annotations

from typing import Any

from app.services.demo_account import (
    close_simulated_position,
    mark_simulated_position,
    connect as demo_connect,
    get_account,
    initialise_demo_schema,
)
from app.services.quick_trading import (
    complete_quick_session,
    evaluate_quick_session,
    get_quick_session,
    list_active_quick_sessions,
    refresh_closing_quick_session_pnl,
    request_quick_session_close_if_deadline,
)


def _session_positions(session_id: str) -> list[dict[str, Any]]:
    initialise_demo_schema()
    with demo_connect() as db:
        rows = db.execute(
            """SELECT p.*, q.setup_id, q.created_at AS session_linked_at
               FROM kitt_quick_demo_positions q
               JOIN kitt_demo_positions p ON p.id = q.position_id
               WHERE q.session_id = ?
               ORDER BY p.opened_at ASC, p.id ASC""",
            (session_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def _session_pnl(positions: list[dict[str, Any]]) -> tuple[float, float]:
    realised = sum(
        float(position.get("realised_pnl") or 0.0)
        for position in positions
        if position.get("status") == "CLOSED"
    )
    floating = sum(
        float(position.get("unrealised_pnl") or 0.0)
        for position in positions
        if position.get("status") == "OPEN"
    )
    return realised, floating


def _fresh_prices(symbols: set[str], source: str | None) -> tuple[dict[str, float], dict[str, Any]]:
    from app.services.market_data import get_market_data
    from app.services.setup_engine import market_data_freshness

    prices: dict[str, float] = {}
    feeds: dict[str, Any] = {}
    if not source:
        return prices, {
            symbol: {"status": "source_unavailable"}
            for symbol in sorted(symbols)
        }
    for symbol in sorted(symbols):
        candles = get_market_data(
            symbol, "M1", 1, closed_only=True, source=source,
        )
        if not candles:
            feeds[symbol] = {"status": "feed_unavailable"}
            continue
        latest = candles[-1]
        freshness = market_data_freshness(latest.get("timestamp"), "M1")
        try:
            close = float(latest.get("close"))
        except (TypeError, ValueError, OverflowError):
            close = 0.0
        if freshness.get("status") != "fresh" or close <= 0:
            feeds[symbol] = {
                "status": freshness.get("status", "invalid_price"),
                "age_seconds": freshness.get("age_seconds"),
            }
            continue
        prices[symbol] = close
        feeds[symbol] = {
            "status": "fresh",
            "price": close,
            "timestamp": latest.get("timestamp"),
            "price_basis": "CLOSED_M1_CANDLE",
        }
    return prices, feeds


def quick_demo_session_feed_ready(
    session_id: str, *, source: str | None
) -> tuple[bool, dict[str, Any]]:
    """Block new session entries unless every existing session position is monitorable."""
    positions = _session_positions(session_id)
    symbols = {
        str(item["symbol"]).upper()
        for item in positions if item.get("status") == "OPEN"
    }
    if not symbols:
        return True, {}
    prices, feeds = _fresh_prices(symbols, source)
    return len(prices) == len(symbols), feeds


def process_quick_demo_session(session_id: str, *, source: str | None) -> dict[str, Any]:
    """Update one VIRTUAL_DEMO session and close only positions linked to it."""
    from app.services.demo_account import get_account
    from app.services.trading_control import autonomous_demo_allowed

    session = get_quick_session(session_id)
    if session is None:
        raise ValueError("Quick Trading session was not found.")
    if session.get("execution_mode") != "VIRTUAL_DEMO":
        raise ValueError("Only a VIRTUAL_DEMO Quick Trading session can use the virtual runtime.")
    if session.get("status") not in {"RUNNING", "CLOSING"}:
        return {
            "status": session.get("status", "inactive").lower(),
            "session": session,
            "broker_orders_enabled": False,
        }

    account = get_account(session["account_id"])
    if not account or not account.get("enabled"):
        raise ValueError("The Quick Trading virtual demo account is unavailable.")

    positions = _session_positions(session_id)
    open_positions = [item for item in positions if item.get("status") == "OPEN"]
    symbols = {str(item["symbol"]).upper() for item in open_positions}
    prices, feeds = _fresh_prices(symbols, source)

    closed_now: list[dict[str, Any]] = []
    blocked_symbols: list[str] = []
    if session["status"] == "RUNNING":
        from app.services.demo_position_monitor import evaluate_position

        for position in open_positions:
            symbol = str(position["symbol"]).upper()
            price = prices.get(symbol)
            if price is None:
                blocked_symbols.append(symbol)
                continue
            mark_simulated_position(position["id"], price)
            trigger = evaluate_position(position, price)
            if trigger:
                closed_now.append(close_simulated_position(
                    position["id"], price, trigger,
                ))
        positions = _session_positions(session_id)
        open_positions = [item for item in positions if item.get("status") == "OPEN"]
        # Do not evaluate a target against stale floating P/L. Every remaining
        # session position must have a fresh mark before the session can change
        # from RUNNING to CLOSING on a profit calculation.
        if not blocked_symbols:
            realised, floating = _session_pnl(positions)
            session = evaluate_quick_session(
                session_id, realised_pnl=realised, floating_pnl=floating, costs=0.0,
            )
        else:
            # A stale quote must never trigger the profit target from stale P/L,
            # but the hard session deadline must still stop new entries.
            session = request_quick_session_close_if_deadline(session_id)

    if session["status"] == "CLOSING":
        close_reason = f"QUICK_SESSION_{session.get('close_reason') or 'CLOSING'}"
        for position in open_positions:
            symbol = str(position["symbol"]).upper()
            price = prices.get(symbol)
            if price is None:
                blocked_symbols.append(symbol)
                continue
            try:
                result = close_simulated_position(
                    position["id"], price, close_reason,
                )
                closed_now.append(result)
            except ValueError as error:
                # Another safe monitor cycle may already have closed the position.
                if "not found" not in str(error).lower():
                    blocked_symbols.append(symbol)

        positions = _session_positions(session_id)
        remaining = sum(item.get("status") == "OPEN" for item in positions)
        if remaining == 0:
            realised, floating = _session_pnl(positions)
            session = refresh_closing_quick_session_pnl(
                session_id, realised_pnl=realised, floating_pnl=floating, costs=0.0,
            )
            session = complete_quick_session(
                session_id, all_session_positions_closed=True,
            )
            from app.services.trading_control import disable_autonomous_demo
            disable_autonomous_demo(
                "Quick Trading session completed; new autonomous Demo entries are paused."
            )

    else:
        remaining = len(open_positions)

    return {
        "status": (
            "completed" if session["status"] == "COMPLETED"
            else "closing_waiting_for_fresh_price" if session["status"] == "CLOSING" and blocked_symbols
            else "closing" if session["status"] == "CLOSING"
            else "running"
        ),
        "session": session,
        "account_id": account["id"],
        "session_position_count": len(positions),
        "open_session_position_count": remaining,
        "positions_closed": closed_now,
        "blocked_symbols": sorted(set(blocked_symbols)),
        "feeds": feeds,
        "autonomous_demo_permission": autonomous_demo_allowed(),
        "execution_mode": "VIRTUAL_DEMO_ONLY",
        "virtual_position_management_enabled": True,
        "broker_orders_enabled": False,
        "order_submission_enabled": False,
        "position_closure_enabled": False,
        "broker_position_closure_enabled": False,
    }


def process_active_quick_demo_sessions(*, source: str | None) -> dict[str, Any]:
    sessions = list_active_quick_sessions("VIRTUAL_DEMO")
    results = []
    for session in sessions:
        try:
            results.append(process_quick_demo_session(session["id"], source=source))
        except Exception as error:
            results.append({
                "status": "error",
                "session_id": session["id"],
                "error": str(error)[:250],
                "broker_orders_enabled": False,
            })
    return {
        "status": "completed",
        "sessions_considered": len(sessions),
        "sessions_completed": sum(item.get("status") == "completed" for item in results),
        "results": results,
        "execution_mode": "VIRTUAL_DEMO_ONLY",
        "virtual_position_management_enabled": True,
        "broker_orders_enabled": False,
        "broker_position_closure_enabled": False,
    }

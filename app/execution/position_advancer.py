from datetime import datetime, timezone
from typing import Any

from app.db.database import get_connection
from app.intelligence.data_access import load_candles


DEFAULT_COSTS = {
    "EURUSD": {"spread": 0.00012, "slippage": 0.00002},
    "XAUUSD": {"spread": 0.30, "slippage": 0.05},
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _as_dict(row: Any) -> dict:
    if row is None:
        return {}
    return dict(row)


def _parse_timestamp(value: Any) -> datetime | None:
    if value is None:
        return None

    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc)

    text = str(value).strip()
    if not text:
        return None

    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError:
        return None


def _candle_timestamp(candle: dict) -> Any:
    return (
        candle.get("timestamp")
        or candle.get("time")
        or candle.get("datetime")
    )


def _costs(symbol: str) -> tuple[float, float]:
    values = DEFAULT_COSTS.get(symbol.upper(), {})
    return float(values.get("spread", 0.0)), float(values.get("slippage", 0.0))


def _exit_reason(position: dict, candle: dict) -> str | None:
    high = float(candle["high"])
    low = float(candle["low"])
    side = str(position["side"]).lower()

    stop_loss = position.get("stop_loss")
    take_profit = position.get("take_profit")

    if side == "long":
        stop_hit = stop_loss is not None and low <= float(stop_loss)
        target_hit = take_profit is not None and high >= float(take_profit)
    else:
        stop_hit = stop_loss is not None and high >= float(stop_loss)
        target_hit = take_profit is not None and low <= float(take_profit)

    # Conservative assumption when both levels occur in one candle.
    if stop_hit:
        return "stop_loss"
    if target_hit:
        return "take_profit"

    return None


def _exit_price(
    position: dict,
    candle: dict,
    reason: str,
    spread: float,
    slippage: float,
) -> float:
    side = str(position["side"]).lower()

    if reason == "stop_loss":
        reference = float(position["stop_loss"])
    elif reason == "take_profit":
        reference = float(position["take_profit"])
    else:
        reference = float(candle["close"])

    # Closing a long is a sell; closing a short is a buy.
    half_spread = spread / 2.0

    if side == "long":
        return reference - half_spread - slippage

    return reference + half_spread + slippage


def _build_trade(
    position: dict,
    exit_price: float,
    reason: str,
    spread: float,
    slippage: float,
    candle_timestamp: Any,
) -> dict:
    entry_price = float(position["entry_price"])
    quantity = float(position["quantity"])
    side = str(position["side"]).lower()

    if side == "long":
        gross_pnl = (exit_price - entry_price) * quantity
    else:
        gross_pnl = (entry_price - exit_price) * quantity

    # Entry and exit transaction costs are both represented.
    estimated_costs = (spread + (slippage * 2.0)) * quantity
    net_pnl = gross_pnl - estimated_costs

    return {
        "entry_price": entry_price,
        "exit_price": exit_price,
        "gross_pnl": gross_pnl,
        "costs": estimated_costs,
        "net_pnl": net_pnl,
        "exit_reason": reason,
        "opened_at": position.get("opened_at") or _utc_now(),
        "closed_at": str(candle_timestamp or _utc_now()),
    }


def advance_open_positions(
    limit: int = 100,
    candle_limit: int = 5000,
) -> dict:
    """
    Advance persisted paper positions using stored historical candles only.

    The entry candle is read from execution_fills. Only candles after that
    fill candle are considered. Each position can be closed only once.
    """
    if not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500")

    if not 2 <= candle_limit <= 20000:
        raise ValueError("candle_limit must be between 2 and 20000")

    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT
                p.*,
                o.source,
                o.client_order_id,
                f.candle_timestamp AS entry_candle_timestamp
            FROM execution_positions p
            JOIN execution_orders o ON o.id = p.order_id
            LEFT JOIN execution_fills f ON f.order_id = o.id
            WHERE p.status = 'open'
            ORDER BY p.opened_at ASC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    results = []
    closed_count = 0
    unchanged_count = 0
    error_count = 0

    for raw_position in rows:
        position = _as_dict(raw_position)

        try:
            dataset = load_candles(
                symbol=position["symbol"],
                timeframe=position["timeframe"],
                limit=candle_limit,
                source=position.get("source"),
            )

            candles = dataset.get("candles", []) if isinstance(dataset, dict) else dataset

            if not isinstance(candles, list) or not candles:
                unchanged_count += 1
                results.append({
                    "position_id": position["id"],
                    "status": "no_historical_candles",
                })
                continue

            entry_time = _parse_timestamp(
                position.get("entry_candle_timestamp")
            )

            if entry_time is None:
                unchanged_count += 1
                results.append({
                    "position_id": position["id"],
                    "status": "missing_entry_timestamp",
                })
                continue

            later_candles = []
            for candle in candles:
                candle_time = _parse_timestamp(_candle_timestamp(candle))
                if candle_time is not None and candle_time > entry_time:
                    later_candles.append((candle_time, candle))

            later_candles.sort(key=lambda item: item[0])

            if not later_candles:
                unchanged_count += 1
                results.append({
                    "position_id": position["id"],
                    "status": "no_newer_candles",
                })
                continue

            spread, slippage = _costs(position["symbol"])
            closure = None

            for candle_time, candle in later_candles:
                reason = _exit_reason(position, candle)

                if reason is None:
                    continue

                exit_price = _exit_price(
                    position=position,
                    candle=candle,
                    reason=reason,
                    spread=spread,
                    slippage=slippage,
                )

                trade = _build_trade(
                    position=position,
                    exit_price=exit_price,
                    reason=reason,
                    spread=spread,
                    slippage=slippage,
                    candle_timestamp=_candle_timestamp(candle),
                )

                closure = {
                    "trade": trade,
                    "reason": reason,
                    "exit_price": exit_price,
                }
                break

            if closure is None:
                unchanged_count += 1
                results.append({
                    "position_id": position["id"],
                    "status": "still_open",
                    "candles_checked": len(later_candles),
                    "latest_candle": str(_candle_timestamp(later_candles[-1][1])),
                })
                continue

            trade = closure["trade"]

            # The conditional update prevents duplicate closure if two
            # advancement requests overlap.
            with get_connection() as conn:
                cursor = conn.execute(
                    """
                    UPDATE execution_positions
                    SET status = 'closed',
                        closed_at = ?
                    WHERE id = ?
                      AND status = 'open'
                    """,
                    (_utc_now(), position["id"]),
                )

                if cursor.rowcount != 1:
                    unchanged_count += 1
                    results.append({
                        "position_id": position["id"],
                        "status": "already_closed",
                    })
                    continue

                conn.execute(
                    """
                    INSERT INTO execution_trades (
                        position_id,
                        entry_price,
                        exit_price,
                        gross_pnl,
                        costs,
                        net_pnl,
                        exit_reason,
                        opened_at,
                        closed_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        position["id"],
                        trade["entry_price"],
                        trade["exit_price"],
                        trade["gross_pnl"],
                        trade["costs"],
                        trade["net_pnl"],
                        trade["exit_reason"],
                        trade["opened_at"],
                        trade["closed_at"],
                    ),
                )

                trade_row = conn.execute(
                    """
                    SELECT id
                    FROM execution_trades
                    WHERE position_id = ?
                    """,
                    (position["id"],),
                ).fetchone()

            trade_id = trade_row["id"] if trade_row else None
            closed_count += 1

            results.append({
                "position_id": position["id"],
                "trade_id": trade_id,
                "status": "closed",
                "exit_reason": closure["reason"],
                "exit_price": closure["exit_price"],
                "net_pnl": trade["net_pnl"],
            })

        except Exception as exc:
            error_count += 1
            results.append({
                "position_id": position.get("id"),
                "status": "error",
                "error": str(exc),
            })

    return {
        "status": "completed",
        "positions_scanned": len(rows),
        "positions_closed": closed_count,
        "positions_unchanged": unchanged_count,
        "errors": error_count,
        "results": results,
        "simulation_mode": "historical_paper",
    }
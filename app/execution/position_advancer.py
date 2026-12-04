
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
    return dict(row) if row is not None else {}


def _parse_timestamp(value: Any) -> datetime | None:
    if value is None:
        return None

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(
                float(value),
                tz=timezone.utc,
            )
        except (ValueError, OverflowError, OSError):
            return None

    text = str(value).strip()

    if not text:
        return None

    try:
        parsed = datetime.fromisoformat(
            text.replace("Z", "+00:00")
        )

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
    values = DEFAULT_COSTS.get(symbol.upper())

    if values is None:
        raise ValueError("Unsupported simulation symbol.")

    return (
        float(values["spread"]),
        float(values["slippage"]),
    )


def _exit_reason(position: dict, candle: dict) -> str | None:
    high = float(candle["high"])
    low = float(candle["low"])
    side = str(position["side"]).lower()

    stop_loss = position.get("stop_loss")
    take_profit = position.get("take_profit")

    if side == "long":
        stop_hit = (
            stop_loss is not None
            and low <= float(stop_loss)
        )
        target_hit = (
            take_profit is not None
            and high >= float(take_profit)
        )

    elif side == "short":
        stop_hit = (
            stop_loss is not None
            and high >= float(stop_loss)
        )
        target_hit = (
            take_profit is not None
            and low <= float(take_profit)
        )

    else:
        raise ValueError("Invalid position side.")

    # Conservative convention: stop takes precedence
    # if both levels are reached in the same candle.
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

    adjustment = spread / 2.0 + slippage

    if side == "long":
        result = reference - adjustment
    else:
        result = reference + adjustment

    if result <= 0:
        raise ValueError("Invalid simulated exit price.")

    return result


def _build_trade(
    position: dict,
    exit_mid: float,
    reason: str,
    exit_spread: float,
    exit_slippage: float,
    candle_timestamp: Any,
) -> dict:
    side = str(position["side"]).lower()
    quantity = float(position["quantity"])
    entry_fill = float(position["entry_price"])

    entry_spread = float(position["entry_spread"])
    entry_slippage = float(position["entry_slippage"])

    if quantity <= 0:
        raise ValueError("Invalid position quantity.")

    if min(
        entry_spread,
        entry_slippage,
        exit_spread,
        exit_slippage,
    ) < 0:
        raise ValueError("Invalid transaction costs.")

    # Reverse the entry-side execution adjustment to recover
    # the historical midpoint used for gross P/L.
    entry_adjustment = entry_spread / 2.0 + entry_slippage

    if side == "long":
        entry_mid = entry_fill - entry_adjustment
    else:
        entry_mid = entry_fill + entry_adjustment

    # Exit price is the actual simulated executable price.
    exit_fill = _exit_price(
        position=position,
        candle={"close": exit_mid},
        reason=reason,
        spread=exit_spread,
        slippage=exit_slippage,
    )

    if side == "long":
        gross_pnl = (exit_mid - entry_mid) * quantity
    else:
        gross_pnl = (entry_mid - exit_mid) * quantity

    # Costs are accounted for exactly once, separately from
    # midpoint-to-midpoint gross P/L.
    costs = (
        entry_adjustment
        + exit_spread / 2.0
        + exit_slippage
    ) * quantity

    net_pnl = gross_pnl - costs

    return {
        "symbol": position["symbol"],
        "timeframe": position["timeframe"],
        "side": side,
        "quantity": quantity,
        "entry_price": entry_fill,
        "exit_price": exit_fill,
        "gross_pnl": gross_pnl,
        "costs": costs,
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
    Advance persisted paper positions using historical candles.

    Only candles strictly after the entry fill candle are considered.
    A position is closed at most once.
    """

    if not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500")

    if not 2 <= candle_limit <= 20000:
        raise ValueError("candle_limit must be between 2 and 20000")

    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT
                p.*,
                o.source,
                f.candle_timestamp AS entry_candle_timestamp,
                f.spread AS entry_spread,
                f.slippage AS entry_slippage
            FROM execution_positions p
            JOIN execution_orders o
                ON o.id = p.order_id
            JOIN execution_fills f
                ON f.order_id = o.id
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

            candles = (
                dataset.get("candles", [])
                if isinstance(dataset, dict)
                else dataset
            )

            if not isinstance(candles, list) or not candles:
                unchanged_count += 1
                results.append({
                    "position_id": position["id"],
                    "status": "no_historical_candles",
                })
                continue

            entry_time = _parse_timestamp(
                position["entry_candle_timestamp"]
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
                candle_time = _parse_timestamp(
                    _candle_timestamp(candle)
                )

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

            exit_spread, exit_slippage = _costs(
                position["symbol"]
            )

            closure = None

            for candle_time, candle in later_candles:
                reason = _exit_reason(position, candle)

                if reason is None:
                    continue

                exit_mid = (
                    float(position["stop_loss"])
                    if reason == "stop_loss"
                    else float(position["take_profit"])
                )

                trade = _build_trade(
                    position=position,
                    exit_mid=exit_mid,
                    reason=reason,
                    exit_spread=exit_spread,
                    exit_slippage=exit_slippage,
                    candle_timestamp=_candle_timestamp(candle),
                )

                closure = trade
                break

            if closure is None:
                unchanged_count += 1
                results.append({
                    "position_id": position["id"],
                    "status": "still_open",
                    "candles_checked": len(later_candles),
                    "latest_candle": str(
                        _candle_timestamp(later_candles[-1][1])
                    ),
                })
                continue

            # Both the status update and trade insertion occur
            # inside one transaction. An insertion failure rolls
            # back the status change.
            with get_connection() as connection:
                cursor = connection.execute(
                    """
                    UPDATE execution_positions
                    SET status = 'closed',
                        closed_at = ?
                    WHERE id = ?
                      AND status = 'open'
                    """,
                    (
                        closure["closed_at"],
                        position["id"],
                    ),
                )

                if cursor.rowcount != 1:
                    unchanged_count += 1
                    results.append({
                        "position_id": position["id"],
                        "status": "already_closed",
                    })
                    continue

                connection.execute(
                    """
                    INSERT INTO execution_trades (
                        position_id,
                        symbol,
                        timeframe,
                        side,
                        quantity,
                        entry_price,
                        exit_price,
                        gross_pnl,
                        costs,
                        net_pnl,
                        exit_reason,
                        opened_at,
                        closed_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        position["id"],
                        closure["symbol"],
                        closure["timeframe"],
                        closure["side"],
                        closure["quantity"],
                        closure["entry_price"],
                        closure["exit_price"],
                        closure["gross_pnl"],
                        closure["costs"],
                        closure["net_pnl"],
                        closure["exit_reason"],
                        closure["opened_at"],
                        closure["closed_at"],
                    ),
                )

                trade_row = connection.execute(
                    """
                    SELECT id
                    FROM execution_trades
                    WHERE position_id = ?
                    """,
                    (position["id"],),
                ).fetchone()

            closed_count += 1

            results.append({
                "position_id": position["id"],
                "trade_id": trade_row["id"] if trade_row else None,
                "status": "closed",
                "exit_reason": closure["exit_reason"],
                "exit_price": closure["exit_price"],
                "gross_pnl": closure["gross_pnl"],
                "costs": closure["costs"],
                "net_pnl": closure["net_pnl"],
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

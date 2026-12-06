import uuid
from datetime import datetime, timezone

from app.db.database import get_connection
from app.intelligence.data_access import load_candles

from app.execution.validation import validate_order
from app.execution.fill_engine import simulate_fill
from app.execution.position_manager import create_position
from app.execution.trade_manager import (
    determine_exit_reason,
    close_position,
)
from app.execution.performance import calculate_performance
from app.execution.market_simulator import (
    get_simulation_costs,
)

from app.services.risk import get_risk_analysis


def _now():
    return datetime.now(timezone.utc).isoformat()


def _exit_fill_price(
    position: dict,
    candle: dict,
    exit_reason: str,
    spread: float,
    slippage: float,
) -> float:

    if exit_reason == "stop_loss":
        reference = float(position["stop_loss"])
    elif exit_reason == "take_profit":
        reference = float(position["take_profit"])
    else:
        reference = float(candle["close"])

    adjustment = spread / 2 + slippage

    if position["side"] == "long":
        price = reference - adjustment
    else:
        price = reference + adjustment

    if price <= 0:
        raise ValueError("Invalid simulated exit price.")

    return price


def simulate_historical_order(
    order: dict,
    daily_loss_r: float,
    drawdown_percent: float,
    open_risk_r: float,
    limit: int = 5000,
    spread: float | None = None,
    slippage: float | None = None,
) -> dict:

    validation = validate_order(order)

    if not validation["valid"]:
        return {
            "status": "rejected",
            "errors": validation["errors"],
        }

    normalized = validation["order"]

    # Risk assessment is required before paper simulation.
    risk_result = get_risk_analysis(
        symbol=normalized["symbol"],
        timeframe=normalized["timeframe"],
        limit=limit,
        source=normalized["source"],
        daily_loss_r=daily_loss_r,
        drawdown_percent=drawdown_percent,
        open_risk_r=open_risk_r,
    )

    assessment = risk_result["risk_assessment"]

    if assessment.get("decision") != "approved_for_paper_research":
        return {
            "status": "rejected",
            "reason": "Risk assessment did not approve paper research.",
            "risk_assessment": assessment,
        }

    dataset = load_candles(
        symbol=normalized["symbol"],
        timeframe=normalized["timeframe"],
        limit=limit,
        source=normalized["source"],
    )

    candles = dataset["candles"]

    if len(candles) < 2:
        return {
            "status": "rejected",
            "reason": "At least two historical candles are required.",
        }

    costs = get_simulation_costs(
        normalized["symbol"],
        spread=spread,
        slippage=slippage,
    )

    # First candle is the entry candle. Subsequent candles
    # are evaluated chronologically for exit conditions.
    fill_result = simulate_fill(
        order=normalized,
        candles=candles,
        spread=costs["spread"],
        slippage=costs["slippage"],
    )

    client_order_id = str(uuid.uuid4())
    timestamp = _now()

    position = create_position(
        order_id=1,
        order=normalized,
        fill=fill_result["fill"],
    )

    position["opened_at"] = fill_result["fill"]["candle_timestamp"]

    exit_result = None

    for candle in candles[1:]:
        reason = determine_exit_reason(
            position=position,
            candle=candle,
        )

        if reason is None:
            continue

        exit_price = _exit_fill_price(
            position=position,
            candle=candle,
            exit_reason=reason,
            spread=costs["spread"],
            slippage=costs["slippage"],
        )

        exit_result = close_position(
            position=position,
            exit_price=exit_price,
            exit_reason=reason,
            exit_timestamp=candle["timestamp"],
        )

        break

    created_at = _now()

    with get_connection() as connection:

        cursor = connection.execute(
            """
            INSERT INTO execution_orders (
                client_order_id,
                symbol,
                timeframe,
                side,
                order_type,
                quantity,
                source,
                stop_loss,
                take_profit,
                status,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                client_order_id,
                normalized["symbol"],
                normalized["timeframe"],
                normalized["side"],
                normalized["order_type"],
                normalized["quantity"],
                normalized["source"],
                normalized["stop_loss"],
                normalized["take_profit"],
                "filled",
                created_at,
                created_at,
            ),
        )

        order_id = cursor.lastrowid
        position["order_id"] = order_id

        fill = fill_result["fill"]

        connection.execute(
            """
            INSERT INTO execution_fills (
                order_id,
                fill_price,
                quantity,
                spread,
                slippage,
                candle_timestamp,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order_id,
                fill["fill_price"],
                fill["quantity"],
                fill["spread"],
                fill["slippage"],
                fill["candle_timestamp"],
                created_at,
            ),
        )

        if exit_result is None:
            cursor = connection.execute(
                """
                INSERT INTO execution_positions (
                    order_id,
                    symbol,
                    timeframe,
                    side,
                    quantity,
                    entry_price,
                    stop_loss,
                    take_profit,
                    status,
                    opened_at,
                    closed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    order_id,
                    position["symbol"],
                    position["timeframe"],
                    position["side"],
                    position["quantity"],
                    position["entry_price"],
                    position["stop_loss"],
                    position["take_profit"],
                    "open",
                    position["opened_at"],
                    None,
                ),
            )

            position_id = cursor.lastrowid

        else:
            closed_position = exit_result["position"]
            trade = exit_result["trade"]

            cursor = connection.execute(
                """
                INSERT INTO execution_positions (
                    order_id,
                    symbol,
                    timeframe,
                    side,
                    quantity,
                    entry_price,
                    stop_loss,
                    take_profit,
                    status,
                    opened_at,
                    closed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    order_id,
                    position["symbol"],
                    position["timeframe"],
                    position["side"],
                    position["quantity"],
                    position["entry_price"],
                    position["stop_loss"],
                    position["take_profit"],
                    "closed",
                    position["opened_at"],
                    closed_position["closed_at"],
                ),
            )

            position_id = cursor.lastrowid

            trade["position_id"] = position_id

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
                    position_id,
                    trade["symbol"],
                    trade["timeframe"],
                    trade["side"],
                    trade["quantity"],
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

    return {
        "status": "completed",
        "simulation_mode": "historical_paper",
        "client_order_id": client_order_id,
        "order_id": order_id,
        "position_id": position_id,
        "order": normalized,
        "fill": fill_result["fill"],
        "position_status": (
            "closed" if exit_result else "open"
        ),
        "trade": (
            exit_result["trade"]
            if exit_result
            else None
        ),
        "risk_assessment": assessment,
        "historical_candles_processed": len(candles),
    }


def get_execution_orders(limit: int = 100) -> list:
    limit = max(1, min(limit, 500))

    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT *
            FROM execution_orders
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    return [dict(row) for row in rows]


def get_execution_positions(
    status: str | None = None,
    limit: int = 100,
) -> list:

    limit = max(1, min(limit, 500))

    with get_connection() as connection:

        if status is None:
            rows = connection.execute(
                """
                SELECT *
                FROM execution_positions
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

        else:
            if status not in {"open", "closed"}:
                raise ValueError("Invalid position status.")

            rows = connection.execute(
                """
                SELECT *
                FROM execution_positions
                WHERE status = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (status, limit),
            ).fetchall()

    return [dict(row) for row in rows]


def get_execution_trades(limit: int = 100) -> list:
    limit = max(1, min(limit, 500))

    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT *
            FROM execution_trades
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    return [dict(row) for row in rows]


def get_execution_performance(limit: int = 500) -> dict:
    trades = get_execution_trades(limit)

    return {
        "simulation_mode": "historical_paper",
        "performance": calculate_performance(trades),
    }

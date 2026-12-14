
import json
from contextlib import nullcontext

from app.db.database import get_connection
from app.intelligence.data_access import load_candles
from app.intelligence.backtest import run_historical_backtest


def execute_historical_backtest(
    symbol: str,
    timeframe: str,
    source: str | None = None,
    limit: int = 5000,
    parameters: dict | None = None,
    spread: float | None = None,
    slippage: float | None = None,
    candle_snapshot: list[dict] | None = None,
    db_connection=None,
) -> dict:
    symbol = str(symbol).upper().strip()
    timeframe = str(timeframe).upper().strip()

    supported_timeframes = {"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"}
    if timeframe not in supported_timeframes:
        raise ValueError("Unsupported backtest timeframe.")

    limit = int(limit)
    if not 101 <= limit <= 10000:
        raise ValueError("limit must be between 101 and 10000.")

    if candle_snapshot is None:
        dataset = load_candles(
            symbol=symbol,
            timeframe=timeframe,
            limit=limit,
            source=source,
        )
        candles = dataset["candles"]
        resolved_source = dataset["source"]
    else:
        if not isinstance(candle_snapshot, list):
            raise ValueError("candle_snapshot must be a list.")

        if not source:
            raise ValueError(
                "A historical data source is required "
                "when supplying a candle snapshot."
            )

        candles = [
            dict(candle)
            for candle in candle_snapshot
        ]
        resolved_source = source

        for candle in candles:
            candle_source = candle.get("source")
            if (
                candle_source is not None
                and candle_source != resolved_source
            ):
                raise ValueError(
                    "Candle snapshot contains multiple data sources."
                )

    if not candles:
        raise ValueError("No historical candles are available.")

    if not isinstance(resolved_source, str) or not resolved_source.strip():
        raise ValueError("A non-empty historical data source is required.")

    result = run_historical_backtest(
        candles=candles,
        symbol=symbol,
        timeframe=timeframe,
        source=resolved_source,
        parameters=parameters,
        spread=spread,
        slippage=slippage,
    )

    connection_context = (
        nullcontext(db_connection)
        if db_connection is not None
        else get_connection()
    )
    with connection_context as connection:
        connection.execute(
            """
            INSERT INTO historical_backtests (
                backtest_id,
                engine_version,
                symbol,
                timeframe,
                source,
                status,
                parameters_json,
                metrics_json,
                dataset_json,
                cost_assumptions_json,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                result["backtest_id"],
                result["engine_version"],
                result["symbol"],
                result["timeframe"],
                result["source"],
                result["status"],
                json.dumps(result["parameters"], allow_nan=False),
                json.dumps(result["metrics"], allow_nan=False),
                json.dumps(result["dataset"], allow_nan=False),
                json.dumps(
                    result["cost_assumptions"],
                    allow_nan=False,
                ),
                result["created_at"],
            ),
        )

        for trade in result["trades"]:
            connection.execute(
                """
                INSERT INTO historical_backtest_trades (
                    trade_id,
                    backtest_id,
                    symbol,
                    timeframe,
                    side,
                    signal_timestamp,
                    entry_timestamp,
                    exit_timestamp,
                    entry_price,
                    exit_price,
                    gross_pnl,
                    costs,
                    net_pnl,
                    exit_reason,
                    trade_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trade["trade_id"],
                    result["backtest_id"],
                    trade["symbol"],
                    trade["timeframe"],
                    trade["side"],
                    trade["signal_timestamp"],
                    trade["entry_timestamp"],
                    trade["exit_timestamp"],
                    trade["entry_price"],
                    trade["exit_price"],
                    trade["gross_pnl"],
                    trade["costs"],
                    trade["net_pnl"],
                    trade["exit_reason"],
                    json.dumps(trade, allow_nan=False),
                ),
            )

    return result


def get_backtest_history(limit: int = 50) -> list[dict]:
    limit = max(1, min(int(limit), 200))

    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT
                id,
                backtest_id,
                symbol,
                timeframe,
                source,
                status,
                metrics_json,
                dataset_json,
                created_at
            FROM historical_backtests
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    results = []

    for row in rows:
        item = dict(row)
        item["metrics"] = json.loads(item.pop("metrics_json"))
        item["dataset"] = json.loads(item.pop("dataset_json"))
        results.append(item)

    return results


def get_backtest_details(backtest_id: str) -> dict | None:
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT *
            FROM historical_backtests
            WHERE backtest_id = ?
            """,
            (backtest_id,),
        ).fetchone()

        if row is None:
            return None

        trades = connection.execute(
            """
            SELECT trade_json
            FROM historical_backtest_trades
            WHERE backtest_id = ?
            ORDER BY entry_timestamp, id
            """,
            (backtest_id,),
        ).fetchall()

    result = dict(row)
    result["parameters"] = json.loads(result.pop("parameters_json"))
    result["metrics"] = json.loads(result.pop("metrics_json"))
    result["dataset"] = json.loads(result.pop("dataset_json"))
    result["cost_assumptions"] = json.loads(
        result.pop("cost_assumptions_json")
    )
    result["trades"] = [
        json.loads(item["trade_json"]) for item in trades
    ]

    return result

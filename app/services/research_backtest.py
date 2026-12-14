
from datetime import datetime, timezone
from hashlib import sha256
import json
from uuid import uuid4

from app.db.database import get_connection
from app.intelligence.data_access import load_candles
from app.services.backtest import execute_historical_backtest
from app.services.research import get_strategy_candidate


def _fingerprint(
    candles: list[dict],
    symbol: str,
    timeframe: str,
    source: str,
) -> str:
    payload = {
        "symbol": symbol,
        "timeframe": timeframe,
        "source": source,
        "candles": [
            [
                candle["timestamp"],
                candle["open"],
                candle["high"],
                candle["low"],
                candle["close"],
                candle.get("volume"),
            ]
            for candle in candles
        ],
    }

    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")

    return sha256(encoded).hexdigest()


def run_research_backtest(
    symbol: str,
    timeframe: str,
    source: str | None,
    run_type: str,
    candidate_id: str | None = None,
    limit: int = 5000,
) -> dict:
    symbol = str(symbol).upper().strip()
    timeframe = str(timeframe).upper().strip()

    if run_type not in {"baseline", "candidate"}:
        raise ValueError("run_type must be baseline or candidate.")

    if run_type == "baseline" and candidate_id is not None:
        raise ValueError("Baseline runs cannot have a candidate_id.")

    if run_type == "candidate" and not candidate_id:
        raise ValueError("Candidate runs require candidate_id.")

    parameters = {}

    if run_type == "candidate":
        candidate = get_strategy_candidate(candidate_id)

        if candidate is None:
            raise ValueError("Strategy candidate was not found.")

        if candidate["symbol"] != symbol:
            raise ValueError("Candidate symbol does not match.")

        if candidate["timeframe"] != timeframe:
            raise ValueError("Candidate timeframe does not match.")

        parameters = candidate["parameters"]

    dataset = load_candles(
        symbol=symbol,
        timeframe=timeframe,
        limit=limit,
        source=source,
    )

    # Create one detached snapshot. Both the fingerprint and
    # the backtest engine must use this exact snapshot.
    candles = [
        dict(candle)
        for candle in dataset["candles"]
    ]
    resolved_source = dataset["source"]

    if not candles:
        raise ValueError("No historical candles are available.")

    if not resolved_source:
        raise ValueError("A single historical data source is required.")

    fingerprint = _fingerprint(
        candles,
        symbol,
        timeframe,
        resolved_source,
    )

    research_run_id = str(uuid4())
    created_at = datetime.now(timezone.utc).isoformat()

    # Persist the historical result, its trades, and research lineage
    # through one connection so any failure rolls the entire lifecycle back.
    with get_connection() as connection:
        backtest = execute_historical_backtest(
            symbol=symbol,
            timeframe=timeframe,
            source=resolved_source,
            limit=limit,
            parameters=parameters,
            candle_snapshot=candles,
            db_connection=connection,
        )

        connection.execute(
            """
            INSERT INTO research_backtest_runs (
                research_run_id,
                backtest_id,
                candidate_id,
                run_type,
                symbol,
                timeframe,
                source,
                dataset_fingerprint,
                period_start,
                period_end,
                parameters_json,
                metrics_json,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                research_run_id,
                backtest["backtest_id"],
                candidate_id,
                run_type,
                symbol,
                timeframe,
                resolved_source,
                fingerprint,
                backtest["dataset"]["period_start"],
                backtest["dataset"]["period_end"],
                json.dumps(backtest["parameters"], allow_nan=False),
                json.dumps(backtest["metrics"], allow_nan=False),
                created_at,
            ),
        )

    return {
        "status": "success",
        "research_run_id": research_run_id,
        "run_type": run_type,
        "candidate_id": candidate_id,
        "backtest_id": backtest["backtest_id"],
        "symbol": symbol,
        "timeframe": timeframe,
        "source": resolved_source,
        "dataset_fingerprint": fingerprint,
        "dataset": backtest["dataset"],
        "parameters": backtest["parameters"],
        "metrics": backtest["metrics"],
        "trade_count": len(backtest["trades"]),
        "execution_enabled": False,
    }


def get_research_backtest_run(
    research_run_id: str,
) -> dict | None:
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT *
            FROM research_backtest_runs
            WHERE research_run_id = ?
            """,
            (research_run_id,),
        ).fetchone()

    if row is None:
        return None

    result = dict(row)
    result["parameters"] = json.loads(result.pop("parameters_json"))
    result["metrics"] = json.loads(result.pop("metrics_json"))
    return result


def get_research_backtest_history(
    limit: int = 50,
) -> list[dict]:
    limit = max(1, min(int(limit), 200))

    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT
                research_run_id,
                backtest_id,
                candidate_id,
                run_type,
                symbol,
                timeframe,
                source,
                dataset_fingerprint,
                period_start,
                period_end,
                metrics_json,
                created_at
            FROM research_backtest_runs
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    results = []

    for row in rows:
        item = dict(row)
        item["metrics"] = json.loads(item.pop("metrics_json"))
        results.append(item)

    return results

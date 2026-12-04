from datetime import datetime, timezone
from uuid import uuid4
import json

from app.db.database import get_connection
from app.services.backtest import get_backtest_details
from app.intelligence.backtest_validation import (
    evaluate_backtest_robustness,
)


def validate_backtest_run(
    backtest_id: str,
    development_fraction: float = 0.70,
    minimum_validation_trades: int = 20,
) -> dict:
    backtest = get_backtest_details(backtest_id)

    if backtest is None:
        raise ValueError("Backtest run was not found.")

    report = evaluate_backtest_robustness(
        trades=backtest["trades"],
        development_fraction=development_fraction,
        minimum_validation_trades=minimum_validation_trades,
    )

    validation_id = str(uuid4())
    created_at = datetime.now(timezone.utc).isoformat()

    result = {
        "validation_id": validation_id,
        "backtest_id": backtest_id,
        "symbol": backtest["symbol"],
        "timeframe": backtest["timeframe"],
        "source": backtest["source"],
        "report": report,
        "created_at": created_at,
    }

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO backtest_validation_reports (
                validation_id,
                backtest_id,
                status,
                report_json,
                created_at
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                validation_id,
                backtest_id,
                report["status"],
                json.dumps(report, allow_nan=False),
                created_at,
            ),
        )

    return result


def get_backtest_validation_history(
    backtest_id: str | None = None,
    limit: int = 50,
) -> list[dict]:
    limit = max(1, min(int(limit), 200))

    with get_connection() as connection:
        if backtest_id:
            rows = connection.execute(
                """
                SELECT *
                FROM backtest_validation_reports
                WHERE backtest_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (backtest_id, limit),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT *
                FROM backtest_validation_reports
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

    results = []

    for row in rows:
        item = dict(row)
        item["report"] = json.loads(item.pop("report_json"))
        results.append(item)

    return results

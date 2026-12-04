from math import isfinite
from datetime import datetime, timezone
from uuid import uuid4
import json

from app.db.database import get_connection


def _load_run(connection, research_run_id: str):
    row = connection.execute(
        """
        SELECT *
        FROM research_backtest_runs
        WHERE research_run_id = ?
        """,
        (research_run_id,),
    ).fetchone()

    if row is None:
        raise ValueError(
            f"Research run not found: {research_run_id}"
        )

    result = dict(row)
    result["metrics"] = json.loads(result["metrics_json"])
    return result


def _finite_metric(metrics: dict, name: str) -> float:
    value = metrics.get(name)

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Missing or invalid metric: {name}")

    value = float(value)

    if not __import__("math").isfinite(value):
        raise ValueError(f"Non-finite metric: {name}")

    return value


def compare_research_backtests(
    candidate_id: str,
    baseline_run_id: str,
    candidate_run_id: str,
    minimum_observations: int = 30,
    minimum_improvement_percent: float = 5.0,
) -> dict:
    minimum_observations = int(minimum_observations)
    minimum_improvement_percent = float(
        minimum_improvement_percent
    )

    if minimum_observations < 1:
        raise ValueError(
            "minimum_observations must be at least 1."
        )

    if (
    not isfinite(minimum_improvement_percent)
    or minimum_improvement_percent < 0
):
        raise ValueError(
            "minimum_improvement_percent cannot be negative."
        )

    with get_connection() as connection:
        baseline = _load_run(connection, baseline_run_id)
        candidate = _load_run(connection, candidate_run_id)

        if baseline["run_type"] != "baseline":
            raise ValueError("First run must be a baseline.")

        if candidate["run_type"] != "candidate":
            raise ValueError("Second run must be a candidate.")

        if candidate["candidate_id"] != candidate_id:
            raise ValueError(
                "Candidate run does not belong to this candidate."
            )

        matching_fields = (
            "symbol",
            "timeframe",
            "source",
            "dataset_fingerprint",
            "period_start",
            "period_end",
        )

        mismatches = [
            field
            for field in matching_fields
            if baseline[field] != candidate[field]
        ]

        if mismatches:
            raise ValueError({
                "message": "Research runs do not use the same dataset.",
                "mismatched_fields": mismatches,
            })

        baseline_metrics = baseline["metrics"]
        candidate_metrics = candidate["metrics"]

        baseline_count = int(
            baseline_metrics.get("trade_count", 0)
        )
        candidate_count = int(
            candidate_metrics.get("trade_count", 0)
        )

        baseline_average = _finite_metric(
            baseline_metrics, "average_net_pnl"
        )
        candidate_average = _finite_metric(
            candidate_metrics, "average_net_pnl"
        )

        baseline_total = _finite_metric(
            baseline_metrics, "net_pnl"
        )
        candidate_total = _finite_metric(
            candidate_metrics, "net_pnl"
        )

        baseline_drawdown = _finite_metric(
            baseline_metrics, "max_drawdown"
        )
        candidate_drawdown = _finite_metric(
            candidate_metrics, "max_drawdown"
        )

        sample_size = min(
            baseline_count,
            candidate_count,
        )

        if baseline_average == 0:
            improvement_percent = None
        else:
            improvement_percent = (
                (candidate_average - baseline_average)
                / abs(baseline_average)
            ) * 100

        checks = {
            "minimum_sample_met": (
                sample_size >= minimum_observations
            ),
            "average_net_pnl_improved": (
                candidate_average > baseline_average
            ),
            "total_net_pnl_improved": (
                candidate_total > baseline_total
            ),
            "drawdown_not_worse": (
                candidate_drawdown <= baseline_drawdown
            ),
            "minimum_improvement_met": (
                improvement_percent is not None
                and improvement_percent
                >= minimum_improvement_percent
            ),
        }

        qualified = all(checks.values())

        result = {
            "status": (
                "qualified_for_further_validation"
                if qualified
                else "not_qualified"
            ),
            "candidate_id": candidate_id,
            "baseline_run_id": baseline_run_id,
            "candidate_run_id": candidate_run_id,
            "symbol": baseline["symbol"],
            "timeframe": baseline["timeframe"],
            "dataset_fingerprint": baseline[
                "dataset_fingerprint"
            ],
            "sample_size": sample_size,
            "baseline": {
                "trade_count": baseline_count,
                "average_net_pnl": baseline_average,
                "net_pnl": baseline_total,
                "max_drawdown": baseline_drawdown,
            },
            "candidate": {
                "trade_count": candidate_count,
                "average_net_pnl": candidate_average,
                "net_pnl": candidate_total,
                "max_drawdown": candidate_drawdown,
            },
            "improvement_percent": improvement_percent,
            "checks": checks,
            "automatic_promotion": False,
            "execution_enabled": False,
        }

        comparison_id = str(uuid4())
        created_at = datetime.now(timezone.utc).isoformat()

        connection.execute(
            """
            INSERT INTO research_backtest_comparisons (
                comparison_id,
                candidate_id,
                baseline_run_id,
                candidate_run_id,
                status,
                result_json,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                comparison_id,
                candidate_id,
                baseline_run_id,
                candidate_run_id,
                result["status"],
                json.dumps(result, allow_nan=False),
                created_at,
            ),
        )

    result["comparison_id"] = comparison_id
    result["created_at"] = created_at
    return result


def get_research_comparison_history(
    candidate_id: str | None = None,
    limit: int = 50,
) -> list[dict]:
    limit = max(1, min(int(limit), 200))

    with get_connection() as connection:
        if candidate_id:
            rows = connection.execute(
                """
                SELECT comparison_id, candidate_id,
                       baseline_run_id, candidate_run_id,
                       status, result_json, created_at
                FROM research_backtest_comparisons
                WHERE candidate_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (candidate_id, limit),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT comparison_id, candidate_id,
                       baseline_run_id, candidate_run_id,
                       status, result_json, created_at
                FROM research_backtest_comparisons
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

    results = []

    for row in rows:
        item = dict(row)
        item["result"] = json.loads(item.pop("result_json"))
        results.append(item)

    return results

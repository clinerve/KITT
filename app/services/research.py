import json
from datetime import datetime, timezone

from app.db.database import get_connection
from app.intelligence.research import (
    validate_candidate_config,
    evaluate_candidate_comparison,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_strategy_candidate(
    name: str,
    description: str,
    base_version: str,
    symbol: str,
    timeframe: str,
    parameters: dict,
) -> dict:
    name = str(name).strip()
    base_version = str(base_version).strip()
    symbol = str(symbol).upper().strip()
    timeframe = str(timeframe).upper().strip()

    if not name:
        raise ValueError("Candidate name is required.")

    if not base_version:
        raise ValueError("Base strategy version is required.")

    if symbol not in {"EURUSD", "XAUUSD"}:
        raise ValueError("Unsupported research symbol.")

    if timeframe not in {
        "M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"
    }:
        raise ValueError("Unsupported research timeframe.")

    validation = validate_candidate_config(parameters)

    if not validation["valid"]:
        raise ValueError("; ".join(validation["errors"]))

    now = _now()

    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO strategy_candidates (
                name,
                description,
                base_version,
                symbol,
                timeframe,
                parameters_json,
                status,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, 'draft', ?, ?)
            """,
            (
                name,
                description,
                base_version,
                symbol,
                timeframe,
                json.dumps(parameters, sort_keys=True),
                now,
                now,
            ),
        )

        candidate_id = cursor.lastrowid

    return get_strategy_candidate(candidate_id)


def get_strategy_candidate(candidate_id: int) -> dict:
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT *
            FROM strategy_candidates
            WHERE id = ?
            """,
            (candidate_id,),
        ).fetchone()

    if row is None:
        raise ValueError(f"Candidate {candidate_id} was not found.")

    candidate = dict(row)
    candidate["parameters"] = json.loads(
        candidate.pop("parameters_json")
    )

    return candidate


def list_strategy_candidates(limit: int = 100) -> dict:
    if not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500.")

    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT
                id,
                name,
                description,
                base_version,
                symbol,
                timeframe,
                status,
                created_at,
                updated_at
            FROM strategy_candidates
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    return {
        "status": "available",
        "candidates": [dict(row) for row in rows],
    }


def record_research_run(run: dict) -> dict:
    required = (
        "run_type",
        "symbol",
        "timeframe",
        "dataset_fingerprint",
        "period_start",
        "period_end",
        "trade_ids",
        "trade_results",
    )

    missing = [key for key in required if key not in run]

    if missing:
        raise ValueError(
            "Missing research run fields: " + ", ".join(missing)
        )

    run_type = str(run["run_type"]).lower()
    symbol = str(run["symbol"]).upper()
    timeframe = str(run["timeframe"]).upper()

    if run_type not in {"baseline", "candidate"}:
        raise ValueError("run_type must be baseline or candidate.")

    if symbol not in {"EURUSD", "XAUUSD"}:
        raise ValueError("Unsupported research symbol.")

    if timeframe not in {
        "M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"
    }:
        raise ValueError("Unsupported research timeframe.")

    fingerprint = str(run["dataset_fingerprint"]).strip()

    if len(fingerprint) < 8:
        raise ValueError("A valid dataset fingerprint is required.")

    trade_ids = run["trade_ids"]
    trade_results = run["trade_results"]

    if not isinstance(trade_ids, list) or not isinstance(trade_results, list):
        raise ValueError("trade_ids and trade_results must be lists.")

    if len(trade_ids) != len(trade_results):
        raise ValueError("Each result must have a matching trade identifier.")

    if len(set(str(item) for item in trade_ids)) != len(trade_ids):
        raise ValueError("Trade identifiers must be unique within a run.")

    if not trade_ids:
        raise ValueError("A research run must contain trade observations.")

    try:
        numeric_results = [float(value) for value in trade_results]
    except (TypeError, ValueError):
        raise ValueError("Trade results must be numeric.")

    import math

    if not all(math.isfinite(value) for value in numeric_results):
        raise ValueError("Trade results must be finite.")

    candidate_id = run.get("candidate_id")

    if run_type == "candidate":
        if candidate_id is None:
            raise ValueError("Candidate runs require candidate_id.")

        candidate = get_strategy_candidate(int(candidate_id))

        if candidate["symbol"] != symbol or candidate["timeframe"] != timeframe:
            raise ValueError(
                "Research run market must match the candidate market."
            )

    elif candidate_id is not None:
        raise ValueError("Baseline runs cannot reference a candidate.")

    period_start = str(run["period_start"])
    period_end = str(run["period_end"])

    if period_start >= period_end:
        raise ValueError("period_start must be earlier than period_end.")

    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO strategy_research_runs (
                candidate_id,
                run_type,
                symbol,
                timeframe,
                dataset_fingerprint,
                period_start,
                period_end,
                trade_ids_json,
                trade_results_json,
                observations,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                candidate_id,
                run_type,
                symbol,
                timeframe,
                fingerprint,
                period_start,
                period_end,
                json.dumps([str(item) for item in trade_ids]),
                json.dumps(numeric_results),
                len(numeric_results),
                _now(),
            ),
        )

        run_id = cursor.lastrowid

    return get_research_run(run_id)


def get_research_run(run_id: int) -> dict:
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT *
            FROM strategy_research_runs
            WHERE id = ?
            """,
            (run_id,),
        ).fetchone()

    if row is None:
        raise ValueError(f"Research run {run_id} was not found.")

    result = dict(row)
    result["trade_ids"] = json.loads(result.pop("trade_ids_json"))
    result["trade_results"] = json.loads(
        result.pop("trade_results_json")
    )

    return result


def compare_strategy_candidate(
    candidate_id: int,
    baseline_run_id: int,
    candidate_run_id: int,
    minimum_observations: int = 30,
    minimum_improvement_percent: float = 5.0,
) -> dict:
    candidate = get_strategy_candidate(candidate_id)
    baseline = get_research_run(baseline_run_id)
    experimental = get_research_run(candidate_run_id)

    if baseline["run_type"] != "baseline":
        raise ValueError("Selected baseline run is not a baseline.")

    if experimental["run_type"] != "candidate":
        raise ValueError("Selected candidate run is not a candidate.")

    if experimental["candidate_id"] != candidate_id:
        raise ValueError("Candidate run belongs to a different candidate.")

    if baseline["symbol"] != candidate["symbol"]:
        raise ValueError("Baseline symbol does not match candidate.")

    if baseline["timeframe"] != candidate["timeframe"]:
        raise ValueError("Baseline timeframe does not match candidate.")

    if baseline["trade_ids"] != experimental["trade_ids"]:
        raise ValueError(
            "Baseline and candidate trade identifiers or ordering differ."
        )

    baseline_input = {
        "run_type": "baseline",
        "symbol": baseline["symbol"],
        "timeframe": baseline["timeframe"],
        "dataset_fingerprint": baseline["dataset_fingerprint"],
        "period_start": baseline["period_start"],
        "period_end": baseline["period_end"],
        "trade_results": baseline["trade_results"],
    }

    candidate_input = {
        "run_type": "candidate",
        "symbol": experimental["symbol"],
        "timeframe": experimental["timeframe"],
        "dataset_fingerprint": experimental["dataset_fingerprint"],
        "period_start": experimental["period_start"],
        "period_end": experimental["period_end"],
        "trade_results": experimental["trade_results"],
    }

    result = evaluate_candidate_comparison(
        baseline_run=baseline_input,
        candidate_run=candidate_input,
        minimum_observations=minimum_observations,
        minimum_improvement_percent=minimum_improvement_percent,
    )

    result["candidate_id"] = candidate_id
    result["baseline_run_id"] = baseline_run_id
    result["candidate_run_id"] = candidate_run_id
    result["created_at"] = _now()

    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO strategy_research_comparisons (
                candidate_id,
                baseline_run_id,
                candidate_run_id,
                result_json,
                status,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                candidate_id,
                baseline_run_id,
                candidate_run_id,
                json.dumps(result, sort_keys=True),
                result["status"],
                result["created_at"],
            ),
        )

        result["comparison_id"] = cursor.lastrowid

    return result


def get_research_comparison_history(
    candidate_id: int | None = None,
    limit: int = 100,
) -> dict:
    if not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500.")

    with get_connection() as conn:
        if candidate_id is None:
            rows = conn.execute(
                """
                SELECT id, candidate_id, baseline_run_id,
                       candidate_run_id, status, created_at
                FROM strategy_research_comparisons
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, candidate_id, baseline_run_id,
                       candidate_run_id, status, created_at
                FROM strategy_research_comparisons
                WHERE candidate_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (candidate_id, limit),
            ).fetchall()

    return {
        "status": "available",
        "comparisons": [dict(row) for row in rows],
    }
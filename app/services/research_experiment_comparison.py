from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import sqlite3
from typing import Any

from app.db.database import get_connection
from app.services.research_experiments import get_research_experiment
from app.services.research_dataset_lineage import validate_comparison_lineage

COMPATIBILITY_FIELDS = (
    "dataset_fingerprint", "symbol", "timeframe",
    "evaluation_engine_version", "backtest_engine_version",
    "split", "cost_assumptions",
)
METRICS = ("net_pnl", "win_rate", "profit_factor", "max_drawdown")


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def initialize_experiment_comparison_schema() -> None:
    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS research_experiment_comparisons (
                comparison_id TEXT PRIMARY KEY,
                baseline_experiment_id TEXT NOT NULL,
                candidate_experiment_id TEXT NOT NULL,
                compatible INTEGER NOT NULL,
                result_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                result_sha256 TEXT
            )
        """)
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(research_experiment_comparisons)").fetchall()}
        if "result_sha256" not in columns:
            connection.execute("ALTER TABLE research_experiment_comparisons ADD COLUMN result_sha256 TEXT")
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_experiment_comparisons_created
            ON research_experiment_comparisons(created_at DESC)
        """)


def _numeric(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def compare_research_experiments(
    baseline_experiment_id: str,
    candidate_experiment_id: str,
) -> dict:
    if not baseline_experiment_id or not candidate_experiment_id:
        raise ValueError("Both experiment IDs are required.")
    if baseline_experiment_id == candidate_experiment_id:
        raise ValueError("Choose two different experiments.")

    baseline = get_research_experiment(baseline_experiment_id)
    candidate = get_research_experiment(candidate_experiment_id)
    if baseline is None or candidate is None:
        raise ValueError("One or both saved experiments were not found.")

    incompatibilities = validate_comparison_lineage(baseline, candidate)
    incompatibilities.extend(
        field for field in COMPATIBILITY_FIELDS
        if baseline.get(field) != candidate.get(field) and field not in incompatibilities
    )
    compatible = not incompatibilities
    partitions: dict[str, Any] = {}
    if compatible:
        for name in ("training", "validation", "test"):
            left = baseline.get("partitions", {}).get(name, {})
            right = candidate.get("partitions", {}).get(name, {})
            left_metrics = left.get("metrics", {}) if isinstance(left, dict) else {}
            right_metrics = right.get("metrics", {}) if isinstance(right, dict) else {}
            deltas = {}
            for metric in METRICS:
                a, b = left_metrics.get(metric), right_metrics.get(metric)
                if _numeric(a) and _numeric(b):
                    deltas[metric] = round(b - a, 8)
                else:
                    deltas[metric] = None
            left_count = left.get("trade_count", 0) if isinstance(left, dict) else 0
            right_count = right.get("trade_count", 0) if isinstance(right, dict) else 0
            partitions[name] = {
                "baseline_trade_count": left_count,
                "candidate_trade_count": right_count,
                "metric_deltas_candidate_minus_baseline": deltas,
                "sample_warning": (
                    "Low sample size: interpret this partition cautiously."
                    if min(left_count or 0, right_count or 0) < 20
                    else None
                ),
                "read_only_evidence": name == "test",
            }

    ordered_ids = (baseline_experiment_id, candidate_experiment_id)
    comparison_id = sha256(_canonical({
        "experiments": ordered_ids,
        "compatibility_fields": COMPATIBILITY_FIELDS,
        "lineage": validate_comparison_lineage(baseline, candidate),
    }).encode("utf-8")).hexdigest()
    result = {
        "comparison_id": comparison_id,
        "status": "comparable" if compatible else "incompatible",
        "compatible": compatible,
        "baseline_experiment_id": baseline_experiment_id,
        "candidate_experiment_id": candidate_experiment_id,
        "incompatibilities": incompatibilities,
        "partitions": partitions,
        "holdout_evidence_read_only": True,
        "strategy_optimisation_permitted_from_holdout": False,
        "disclaimer": (
            "Research evidence only. Comparisons do not establish future performance "
            "or authorise execution. Final test-partition evidence is read-only."
        ),
    }
    initialize_experiment_comparison_schema()
    now = datetime.now(timezone.utc).isoformat()
    result_json = _canonical(result)
    result_hash = sha256(result_json.encode("utf-8")).hexdigest()
    with get_connection() as connection:
        cursor = connection.execute("""
            INSERT OR IGNORE INTO research_experiment_comparisons
            (comparison_id, baseline_experiment_id, candidate_experiment_id,
             compatible, result_json, created_at, result_sha256)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            comparison_id, baseline_experiment_id, candidate_experiment_id,
            int(compatible), result_json, now, result_hash,
        ))
        row = connection.execute(
            "SELECT result_json, result_sha256 FROM research_experiment_comparisons WHERE comparison_id = ?",
            (comparison_id,),
        ).fetchone()
    if row is None:
        raise sqlite3.DatabaseError("Experiment comparison persistence failed.")
    actual_hash = sha256(row["result_json"].encode("utf-8")).hexdigest()
    if row["result_sha256"] and actual_hash != row["result_sha256"]:
        raise sqlite3.DatabaseError("Stored experiment comparison integrity verification failed.")
    saved = json.loads(row["result_json"])
    saved["integrity"] = {
        "status": "verified" if row["result_sha256"] else "legacy_unverified",
        "result_sha256": row["result_sha256"],
        "deduplicated": cursor.rowcount == 0,
    }
    return saved


def list_research_experiment_comparisons(limit: int = 50) -> dict:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200.")
    initialize_experiment_comparison_schema()
    with get_connection() as connection:
        rows = connection.execute("""
            SELECT comparison_id, baseline_experiment_id, candidate_experiment_id,
                   compatible, created_at
            FROM research_experiment_comparisons
            ORDER BY created_at DESC, comparison_id DESC LIMIT ?
        """, (limit,)).fetchall()
    return {"items": [dict(row) for row in rows], "count": len(rows)}

from __future__ import annotations

from typing import Any

from app.services.research_experiments import get_research_experiment
from app.services.research_dataset_lineage import validate_comparison_lineage


COMPATIBILITY_FIELDS = (
    "dataset_fingerprint",
    "symbol",
    "timeframe",
    "evaluation_engine_version",
    "backtest_engine_version",
    "split",
    "cost_assumptions",
)
REGIME_METRICS = (
    "trade_count",
    "win_rate",
    "net_pnl",
    "average_net_pnl",
    "profit_factor",
    "maximum_drawdown",
)


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def compare_regime_conditioned_experiments(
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
    partitions: dict[str, Any] = {}
    if not incompatibilities:
        for partition_name in ("training", "validation", "test"):
            left_partition = baseline.get("partitions", {}).get(partition_name, {})
            right_partition = candidate.get("partitions", {}).get(partition_name, {})
            left_attr = left_partition.get("regime_attribution", {}) if isinstance(left_partition, dict) else {}
            right_attr = right_partition.get("regime_attribution", {}) if isinstance(right_partition, dict) else {}
            left_groups = left_attr.get("by_regime_and_volatility", {}) if isinstance(left_attr, dict) else {}
            right_groups = right_attr.get("by_regime_and_volatility", {}) if isinstance(right_attr, dict) else {}
            group_names = sorted(set(left_groups) | set(right_groups))
            groups = {}
            for group_name in group_names:
                left = left_groups.get(group_name, {})
                right = right_groups.get(group_name, {})
                deltas = {}
                for metric in REGIME_METRICS:
                    a, b = left.get(metric), right.get(metric)
                    deltas[metric] = round(b - a, 8) if _number(a) and _number(b) else None
                left_count = left.get("trade_count", 0) if isinstance(left, dict) else 0
                right_count = right.get("trade_count", 0) if isinstance(right, dict) else 0
                groups[group_name] = {
                    "baseline": left or None,
                    "candidate": right or None,
                    "metric_deltas_candidate_minus_baseline": deltas,
                    "sample_warning": (
                        "At least one group has fewer than five observations; "
                        "treat its metrics as descriptive only."
                        if min(left_count or 0, right_count or 0) < 5
                        else None
                    ),
                }
            partitions[partition_name] = {
                "status": (
                    "available" if left_groups and right_groups
                    else "missing_regime_evidence"
                ),
                "groups": groups,
                "read_only_evidence": partition_name == "test",
            }

    return {
        "status": "comparable" if not incompatibilities else "incompatible",
        "compatible": not incompatibilities,
        "baseline_experiment_id": baseline_experiment_id,
        "candidate_experiment_id": candidate_experiment_id,
        "incompatibilities": incompatibilities,
        "partitions": partitions,
        "holdout_evidence_read_only": True,
        "strategy_optimisation_permitted_from_holdout": False,
        "interpretation": (
            "Compare like-for-like regime groups only. Missing groups are not zero "
            "performance, and small samples are descriptive rather than conclusive."
        ),
        "disclaimer": (
            "Historical research comparison only. No group is ranked as a future "
            "opportunity, and final test-partition evidence remains read-only."
        ),
    }

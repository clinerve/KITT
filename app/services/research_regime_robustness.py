from __future__ import annotations

from math import isfinite
from typing import Any

REGIME_ROBUSTNESS_VERSION = "1.0.0"
DEFAULT_MINIMUM_GROUP_SAMPLE = 5


def assess_regime_robustness(
    attribution: dict[str, Any],
    minimum_group_sample: int = DEFAULT_MINIMUM_GROUP_SAMPLE,
) -> dict:
    """Describe how historical outcomes are distributed across regime groups."""
    if not isinstance(attribution, dict):
        raise ValueError("attribution must be an object.")
    if (
        isinstance(minimum_group_sample, bool)
        or not isinstance(minimum_group_sample, int)
        or not 2 <= minimum_group_sample <= 100
    ):
        raise ValueError("minimum_group_sample must be an integer from 2 to 100.")

    groups = attribution.get("by_regime_and_volatility", {})
    if not isinstance(groups, dict):
        raise ValueError("Regime attribution groups must be an object.")

    normalized = []
    for name, metrics in groups.items():
        if not isinstance(name, str) or not isinstance(metrics, dict):
            raise ValueError("Each regime group must have a name and metrics object.")
        count = metrics.get("trade_count")
        net_pnl = metrics.get("net_pnl")
        if (
            isinstance(count, bool) or not isinstance(count, int) or count < 0
            or isinstance(net_pnl, bool) or not isinstance(net_pnl, (int, float))
            or not isfinite(float(net_pnl))
        ):
            raise ValueError("Regime group count and net_pnl must be valid finite values.")
        normalized.append({
            "name": name,
            "trade_count": count,
            "net_pnl": float(net_pnl),
        })

    classified = attribution.get("classified_trades", 0)
    unclassified = attribution.get("unclassified_trades", 0)
    if (
        isinstance(classified, bool) or not isinstance(classified, int) or classified < 0
        or isinstance(unclassified, bool) or not isinstance(unclassified, int) or unclassified < 0
    ):
        raise ValueError("Attribution trade counts must be non-negative integers.")

    eligible = [item for item in normalized if item["trade_count"] >= minimum_group_sample]
    small = [item for item in normalized if item["trade_count"] < minimum_group_sample]
    positive = sum(item["net_pnl"] > 0 for item in eligible)
    negative = sum(item["net_pnl"] < 0 for item in eligible)
    flat = sum(item["net_pnl"] == 0 for item in eligible)
    positive_group_pnl = sum(max(0.0, item["net_pnl"]) for item in eligible)
    positive_concentration = (
        max((max(0.0, item["net_pnl"]) for item in eligible), default=0.0)
        / positive_group_pnl
        if positive_group_pnl > 0 else None
    )

    return {
        "version": REGIME_ROBUSTNESS_VERSION,
        "status": "assessed" if eligible else "insufficient_sample",
        "minimum_group_sample": minimum_group_sample,
        "classified_trades": classified,
        "unclassified_trades": unclassified,
        "observed_group_count": len(normalized),
        "eligible_group_count": len(eligible),
        "small_sample_group_count": len(small),
        "positive_groups": positive,
        "negative_groups": negative,
        "flat_groups": flat,
        "positive_group_consistency_percent": (
            round(positive / len(eligible) * 100, 2) if eligible else None
        ),
        "largest_positive_group_share_percent": (
            round(positive_concentration * 100, 2)
            if positive_concentration is not None else None
        ),
        "groups": [
            {
                "name": item["name"],
                "trade_count": item["trade_count"],
                "net_pnl": round(item["net_pnl"], 8),
                "sample_status": (
                    "eligible_for_descriptive_summary"
                    if item["trade_count"] >= minimum_group_sample
                    else "small_sample"
                ),
            }
            for item in sorted(normalized, key=lambda item: item["name"])
        ],
        "limitations": [
            "Regime groups are descriptive and do not establish causal effects.",
            "A group meeting the minimum sample threshold may still be statistically uncertain.",
            "Positive-group consistency and concentration are not forecasts or strategy rankings.",
            "Groups are defined by the regime classifier and may change with market conditions.",
        ],
        "controls": {
            "parameter_optimization_performed": False,
            "holdout_used_for_optimization": False,
            "future_performance_inference": False,
            "execution_enabled": False,
        },
    }

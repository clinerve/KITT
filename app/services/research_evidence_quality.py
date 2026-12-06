from __future__ import annotations

from math import isfinite
from typing import Any

EVIDENCE_QUALITY_VERSION = "1.0.0"
_SAMPLE_GRADES = {"insufficient", "preliminary", "moderate_sample", "larger_sample"}


def assess_research_evidence_quality(
    data_quality: dict[str, Any],
    trade_count: int,
    statistical_assessment: dict[str, Any],
    chronological_stability: dict[str, Any],
    regime_robustness: dict[str, Any],
    partition_controls: dict[str, Any],
) -> dict:
    """Summarise historical evidence limitations without predicting outcomes."""
    if not isinstance(data_quality, dict):
        raise ValueError("data_quality must be an object.")
    if isinstance(trade_count, bool) or not isinstance(trade_count, int) or trade_count < 0:
        raise ValueError("trade_count must be a non-negative integer.")
    for name, value in (
        ("statistical_assessment", statistical_assessment),
        ("chronological_stability", chronological_stability),
        ("regime_robustness", regime_robustness),
        ("partition_controls", partition_controls),
    ):
        if not isinstance(value, dict):
            raise ValueError(f"{name} must be an object.")

    sample_grade = statistical_assessment.get("sample_grade")
    if sample_grade not in _SAMPLE_GRADES:
        raise ValueError("statistical_assessment has an unsupported sample_grade.")
    observations = statistical_assessment.get("observations")
    if isinstance(observations, bool) or not isinstance(observations, int) or observations != trade_count:
        raise ValueError("Statistical observations must match trade_count.")

    quality_score = data_quality.get("quality_score")
    if isinstance(quality_score, bool) or not isinstance(quality_score, (int, float)) or not isfinite(float(quality_score)) or not 0 <= quality_score <= 100:
        raise ValueError("data_quality quality_score must be finite and between 0 and 100.")
    data_status = data_quality.get("status")
    if data_status not in ("healthy", "warning", "failed"):
        raise ValueError("data_quality status is invalid.")

    stability_status = chronological_stability.get("status")
    consistency = chronological_stability.get("consistency_percent")
    if stability_status == "completed":
        if isinstance(consistency, bool) or not isinstance(consistency, (int, float)) or not isfinite(float(consistency)) or not 0 <= consistency <= 100:
            raise ValueError("Completed chronological stability requires a valid consistency_percent.")
    elif stability_status != "insufficient_data":
        raise ValueError("chronological_stability status is invalid.")

    eligible_groups = regime_robustness.get("eligible_group_count", 0)
    small_groups = regime_robustness.get("small_sample_group_count", 0)
    for name, value in (("eligible_group_count", eligible_groups), ("small_sample_group_count", small_groups)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"regime_robustness {name} must be a non-negative integer.")

    required_controls = {
        "signals_scored_only_inside_own_partition": True,
        "positions_closed_within_own_partition": True,
        "test_partition_used_for_parameter_tuning": False,
        "parameter_optimization_performed": False,
    }
    control_failures = [name for name, expected in required_controls.items() if partition_controls.get(name) is not expected]
    isolation_status = "verified" if not control_failures else "failed"

    data_dimension = "failed" if data_status == "failed" else "warnings_present" if data_status == "warning" or quality_score < 100 else "healthy"
    chronology_dimension = (
        "not_assessable" if stability_status == "insufficient_data"
        else "consistent" if consistency >= 75
        else "mixed" if consistency >= 50
        else "inconsistent"
    )
    regime_dimension = "multiple_eligible_groups" if eligible_groups >= 2 else "one_eligible_group" if eligible_groups == 1 else "insufficient_group_samples"

    limitations = []
    if data_dimension != "healthy":
        limitations.append("Dataset integrity diagnostics found warnings or errors.")
    if sample_grade in ("insufficient", "preliminary"):
        limitations.append("The trade sample is too small for strong statistical interpretation.")
    if chronology_dimension == "not_assessable":
        limitations.append("There are too few observations to assess chronological consistency.")
    elif chronology_dimension in ("mixed", "inconsistent"):
        limitations.append("Results are not consistently positive across chronological windows.")
    if regime_dimension != "multiple_eligible_groups":
        limitations.append("There is insufficient coverage across multiple regime groups.")
    if small_groups:
        limitations.append(f"{small_groups} regime group(s) remain below the descriptive sample threshold.")
    if isolation_status == "failed":
        limitations.append("One or more partition-isolation safeguards could not be verified.")

    if isolation_status == "failed" or data_dimension == "failed" or sample_grade == "insufficient":
        grade = "insufficient"
    elif sample_grade == "preliminary" or chronology_dimension == "not_assessable":
        grade = "preliminary"
    elif sample_grade == "larger_sample" and data_dimension == "healthy" and chronology_dimension == "consistent" and regime_dimension == "multiple_eligible_groups" and small_groups == 0:
        grade = "broader_historical_evidence"
    else:
        grade = "developing_historical_evidence"

    return {
        "version": EVIDENCE_QUALITY_VERSION,
        "status": "assessed",
        "grade": grade,
        "dimensions": {
            "data_integrity": data_dimension,
            "data_quality_score": round(float(quality_score), 2),
            "trade_sample": sample_grade,
            "trade_observations": trade_count,
            "chronological_consistency": chronology_dimension,
            "positive_chronological_windows_percent": round(float(consistency), 2) if stability_status == "completed" else None,
            "regime_coverage": regime_dimension,
            "eligible_regime_groups": eligible_groups,
            "small_sample_regime_groups": small_groups,
            "partition_isolation": isolation_status,
        },
        "limitations": limitations,
        "interpretation": "This is a transparent summary of historical evidence quality, not a probability of success, confidence in a future signal, forecast, strategy ranking or execution permission.",
        "controls": {
            "synthetic_confidence_score_created": False,
            "profitability_used_to_grade_evidence": False,
            "future_performance_inference": False,
            "parameter_optimization_performed": False,
            "holdout_used_for_optimization": False,
            "execution_enabled": False,
        },
    }

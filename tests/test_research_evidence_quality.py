import pytest

from app.services.research_evidence_quality import assess_research_evidence_quality


def payload():
    return (
        {"status": "healthy", "quality_score": 100, "errors": [], "warnings": []},
        120,
        {"sample_grade": "larger_sample", "observations": 120},
        {"status": "completed", "consistency_percent": 100},
        {"eligible_group_count": 3, "small_sample_group_count": 0},
        {
            "signals_scored_only_inside_own_partition": True,
            "positions_closed_within_own_partition": True,
            "test_partition_used_for_parameter_tuning": False,
            "parameter_optimization_performed": False,
        },
    )


def test_broader_historical_evidence_requires_all_dimensions():
    result = assess_research_evidence_quality(*payload())
    assert result["grade"] == "broader_historical_evidence"
    assert result["dimensions"]["partition_isolation"] == "verified"
    assert result["controls"]["synthetic_confidence_score_created"] is False
    assert result["controls"]["profitability_used_to_grade_evidence"] is False


def test_small_sample_caps_grade_even_with_clean_data():
    args = list(payload())
    args[1] = 12
    args[2] = {"sample_grade": "insufficient", "observations": 12}
    result = assess_research_evidence_quality(*args)
    assert result["grade"] == "insufficient"
    assert "too small" in " ".join(result["limitations"])


def test_data_warnings_prevent_broader_grade():
    args = list(payload())
    args[0] = {"status": "warning", "quality_score": 90}
    result = assess_research_evidence_quality(*args)
    assert result["grade"] == "developing_historical_evidence"
    assert result["dimensions"]["data_integrity"] == "warnings_present"


def test_chronological_inconsistency_is_reported():
    args = list(payload())
    args[3] = {"status": "completed", "consistency_percent": 25}
    result = assess_research_evidence_quality(*args)
    assert result["dimensions"]["chronological_consistency"] == "inconsistent"
    assert result["grade"] == "developing_historical_evidence"


def test_missing_partition_safeguard_fails_grade():
    args = list(payload())
    args[5] = dict(args[5], positions_closed_within_own_partition=False)
    result = assess_research_evidence_quality(*args)
    assert result["grade"] == "insufficient"
    assert result["dimensions"]["partition_isolation"] == "failed"


def test_regime_coverage_and_small_samples_are_explicit():
    args = list(payload())
    args[4] = {"eligible_group_count": 1, "small_sample_group_count": 2}
    result = assess_research_evidence_quality(*args)
    assert result["dimensions"]["regime_coverage"] == "one_eligible_group"
    assert result["dimensions"]["small_sample_regime_groups"] == 2


@pytest.mark.parametrize("bad_count", [True, -1, 1.5, "3"])
def test_rejects_invalid_trade_count(bad_count):
    args = list(payload())
    args[1] = bad_count
    with pytest.raises(ValueError, match="trade_count"):
        assess_research_evidence_quality(*args)


def test_rejects_statistics_count_mismatch():
    args = list(payload())
    args[2] = {"sample_grade": "larger_sample", "observations": 119}
    with pytest.raises(ValueError, match="match trade_count"):
        assess_research_evidence_quality(*args)


def test_rejects_invalid_chronological_consistency():
    args = list(payload())
    args[3] = {"status": "completed", "consistency_percent": float("nan")}
    with pytest.raises(ValueError, match="consistency_percent"):
        assess_research_evidence_quality(*args)

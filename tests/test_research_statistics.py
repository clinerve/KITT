import pytest

from app.intelligence.research_statistics import (
    assess_chronological_stability,
    assess_research_statistics,
)


def test_wilson_interval_is_bounded_and_sample_grade_is_cautious():
    result = assess_research_statistics([1.0] * 10)
    interval = result["win_rate_confidence_interval"]
    assert interval["lower_percent"] < 100
    assert interval["upper_percent"] <= 100
    assert result["sample_grade"] == "insufficient"
    assert result["observations"] == 10


def test_mean_interval_and_larger_sample_grade():
    result = assess_research_statistics([1.0, -1.0] * 50)
    interval = result["average_net_pnl_confidence_interval"]
    assert interval["lower"] < 0 < interval["upper"]
    assert result["sample_grade"] == "larger_sample"
    assert result["controls"]["future_performance_inference"] is False


def test_empty_and_single_observation_are_handled():
    empty = assess_research_statistics([])
    single = assess_research_statistics([2.5])
    assert empty["win_rate_confidence_interval"] is None
    assert single["average_net_pnl_confidence_interval"] is None
    assert single["observations"] == 1


@pytest.mark.parametrize("values", [[float("nan")], [float("inf")], [True], ["bad"]])
def test_invalid_outcomes_are_rejected(values):
    with pytest.raises(ValueError, match="numeric and finite"):
        assess_research_statistics(values)


def test_chronological_stability_preserves_order_and_reports_consistency():
    result = assess_chronological_stability([1, 1, 1, 1, -2, -2, -2, -2, 1, 1, 1, 1, 2, 2, 2, 2])
    assert result["status"] == "completed"
    assert result["positive_windows"] == 3
    assert [item["start_index"] for item in result["windows"]] == [0, 4, 8, 12]
    assert result["windows"][1]["positive_net_pnl"] is False


def test_chronological_stability_requires_minimum_per_window():
    result = assess_chronological_stability([1, -1, 1, -1] * 2)
    assert result["status"] == "insufficient_data"
    assert result["windows"] == []

import pytest

from app.services.research_regime_robustness import assess_regime_robustness


def test_regime_robustness_reports_coverage_consistency_and_concentration():
    result = assess_regime_robustness({
        "classified_trades": 18,
        "unclassified_trades": 2,
        "by_regime_and_volatility": {
            "trend/normal": {"trade_count": 8, "net_pnl": 12.0},
            "range/low": {"trade_count": 6, "net_pnl": 4.0},
            "trend/high": {"trade_count": 4, "net_pnl": -9.0},
        },
    })
    assert result["status"] == "assessed"
    assert result["eligible_group_count"] == 2
    assert result["small_sample_group_count"] == 1
    assert result["positive_groups"] == 2
    assert result["positive_group_consistency_percent"] == 100.0
    assert result["largest_positive_group_share_percent"] == 75.0
    assert result["controls"]["future_performance_inference"] is False


def test_regime_robustness_returns_insufficient_sample_when_no_group_qualifies():
    result = assess_regime_robustness({
        "classified_trades": 4,
        "unclassified_trades": 0,
        "by_regime_and_volatility": {
            "trend/normal": {"trade_count": 4, "net_pnl": 3.0},
        },
    })
    assert result["status"] == "insufficient_sample"
    assert result["positive_group_consistency_percent"] is None
    assert result["largest_positive_group_share_percent"] is None


@pytest.mark.parametrize("bad", [True, -1, 1.5, float("nan"), "invalid"])
def test_regime_robustness_rejects_invalid_group_metrics(bad):
    with pytest.raises(ValueError):
        assess_regime_robustness({
            "classified_trades": 1,
            "unclassified_trades": 0,
            "by_regime_and_volatility": {
                "trend/normal": {"trade_count": bad, "net_pnl": 1.0},
            },
        })


def test_regime_robustness_rejects_invalid_minimum_sample():
    with pytest.raises(ValueError, match="minimum_group_sample"):
        assess_regime_robustness({}, minimum_group_sample=1)

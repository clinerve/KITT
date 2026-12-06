import pytest

from app.intelligence.research_explanation import build_research_explanation


def sample_report():
    return {
        "symbol": "EURUSD",
        "timeframe": "H1",
        "snapshot": {"snapshot_status": "available"},
        "evidence_inputs": {
            "primary_trend": "bullish",
            "primary_momentum": "bearish",
            "structure": "bullish",
            "volatility": "normal",
            "context_timeframe_agreement": "mixed",
            "data_quality": "healthy",
        },
        "evidence": {"score": 68.5, "label": "moderate_evidence_alignment", "coverage_percent": 100},
        "structure": {"status": "ready", "classification": "higher_high_higher_low"},
        "market_regime": {"status": "ready", "regime": "trending"},
        "multi_timeframe": {
            "agreement": "mixed",
            "timeframes_available": 2,
            "timeframes_requested": 3,
            "intelligence_summary": {
                "trend_agreement": "mixed",
                "coverage": {"trend": 2, "requested": 3},
                "conflicts": [{"timeframe": "H4", "trend": "bearish", "structure": "bullish"}],
            },
        },
    }


def test_explanation_surfaces_measured_findings_and_conflicts():
    result = build_research_explanation(sample_report())
    titles = [item["title"] for item in result["findings"]]
    assert result["version"] == "1.0.0"
    assert any("trend: bullish" in title for title in titles)
    assert any("momentum: bearish" in title for title in titles)
    assert any("Evidence conflict on H4" in title for title in titles)
    assert result["disagreements_count"] == 1
    assert "68.5/100" in result["summary"]


def test_explanation_reports_missing_data_without_inventing_values():
    report = sample_report()
    report["structure"] = {"status": "insufficient_swings"}
    report["market_regime"] = {"status": "insufficient_data"}
    for key in ("primary_trend", "primary_momentum", "structure", "volatility", "context_timeframe_agreement"):
        report["evidence_inputs"][key] = "unknown"
    report["evidence"]["score"] = None
    result = build_research_explanation(report)
    assert result["limitations"]
    assert "unavailable" in result["summary"]
    assert result["disagreements_count"] == 1


def test_explanation_rejects_non_report_input():
    with pytest.raises(ValueError, match="report object"):
        build_research_explanation(None)

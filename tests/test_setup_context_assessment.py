from app.services.setup_context_assessment import assess_setup_context


def make_inputs(direction="BUY", context="bullish", structure="bullish", confirmed="bullish", trend="bullish"):
    return (
        {"direction": direction, "status": "PENDING", "score": 85},
        {
            "evidence_inputs": {
                "primary_trend": trend,
                "context_timeframe_agreement": context,
            },
            "structure": {"direction": structure},
            "multi_timeframe": {"agreement": context},
        },
        {"structure": {"direction": confirmed}},
    )


def test_context_assessment_accepts_fully_aligned_research_candidate():
    setup, research, price_action = make_inputs()
    result = assess_setup_context(setup, research, price_action)

    assert result["status"] == "context_aligned"
    assert len(result["aligned_components"]) == 4
    assert result["execution_enabled"] is False


def test_context_assessment_flags_higher_timeframe_conflict():
    setup, research, price_action = make_inputs(context="bearish")
    result = assess_setup_context(setup, research, price_action)

    assert result["status"] == "conflicting_evidence"
    assert "higher_timeframe_context" in result["conflicts"]


def test_context_assessment_does_not_promote_wait_setups():
    setup, research, price_action = make_inputs()
    setup.update({"direction": "WAIT", "status": "WAIT"})
    result = assess_setup_context(setup, research, price_action)

    assert result["status"] == "no_candidate"
    assert result["aligned_components"] == []


def test_context_assessment_keeps_missing_structure_unqualified():
    setup, research, price_action = make_inputs(confirmed="unknown")
    result = assess_setup_context(setup, research, price_action)

    assert result["status"] == "insufficient_context"
    assert "confirmed_bar_structure" in result["missing_components"]

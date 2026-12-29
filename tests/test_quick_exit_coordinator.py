from __future__ import annotations

import pytest

from app.services.quick_exit_coordinator import evaluate_quick_position_exit


def test_protective_stop_has_highest_exit_priority():
    result = evaluate_quick_position_exit(
        current_net_profit=20,
        equity_reference=100,
        selected_tier="A",
        trailing_enabled=True,
        protective_stop_triggered=True,
        session_target_reached=True,
        session_deadline_reached=True,
    )
    assert result["decision"] == "CLOSE"
    assert result["reason"] == "PROTECTIVE_STOP"
    assert result["broker_command_queued"] is False


def test_session_target_precedes_deadline_and_position_tier():
    result = evaluate_quick_position_exit(
        current_net_profit=20,
        equity_reference=100,
        selected_tier="A",
        session_target_reached=True,
        session_deadline_reached=True,
    )
    assert result["reason"] == "SESSION_TARGET"


def test_session_deadline_precedes_position_tier_and_trail():
    result = evaluate_quick_position_exit(
        current_net_profit=20,
        peak_net_profit=30,
        equity_reference=100,
        selected_tier="A",
        trailing_enabled=True,
        session_deadline_reached=True,
    )
    assert result["reason"] == "SESSION_DEADLINE"


@pytest.mark.parametrize(
    ("tier", "expected"),
    [("A", 15), ("B", 25), ("C", 50), ("D", 100)],
)
def test_tier_threshold_is_percentage_of_fixed_session_equity(tier, expected):
    result = evaluate_quick_position_exit(
        current_net_profit=expected,
        equity_reference=100,
        selected_tier=tier,
    )
    assert result["decision"] == "CLOSE"
    assert result["reason"] == "POSITION_TIER"
    assert result["tier_profit_threshold"] == expected


def test_tier_threshold_is_evaluated_per_position_and_does_not_aggregate():
    result = evaluate_quick_position_exit(
        current_net_profit=14.99,
        equity_reference=100,
        selected_tier="A",
    )
    assert result["decision"] == "HOLD"
    assert result["reason"] is None
    assert result["tier_profit_threshold"] == 15


def test_optional_trail_closes_only_after_30_percent_peak_retracement():
    result = evaluate_quick_position_exit(
        current_net_profit=3,
        peak_net_profit=10,
        equity_reference=100,
        trailing_enabled=True,
    )
    assert result["decision"] == "CLOSE"
    assert result["reason"] == "PROFIT_TRAIL"
    assert result["protected_profit_floor"] == 3


def test_disabled_trail_never_requests_trail_exit():
    result = evaluate_quick_position_exit(
        current_net_profit=2,
        peak_net_profit=10,
        equity_reference=100,
        trailing_enabled=False,
    )
    assert result["decision"] == "HOLD"
    assert result["reason"] is None
    assert result["peak_net_profit"] == 10
    assert result["trailing_enabled"] is False


def test_peak_is_monotonic_and_position_specific_input_is_returned():
    result = evaluate_quick_position_exit(
        current_net_profit=8,
        peak_net_profit=12,
        equity_reference=100,
        trailing_enabled=True,
    )
    assert result["peak_net_profit"] == 12
    assert result["protected_profit_floor"] == 3.6
    assert result["decision"] == "HOLD"
    assert result["reason"] is None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"equity_reference": 0},
        {"equity_reference": float("nan")},
        {"equity_reference": float("inf")},
        {"equity_reference": True},
        {"equity_reference": 100, "selected_tier": "E"},
        {"equity_reference": 100, "trailing_enabled": 1},
    ],
)
def test_invalid_exit_inputs_fail_closed(kwargs):
    args = {"current_net_profit": 1, "equity_reference": 100}
    args.update(kwargs)
    with pytest.raises(ValueError):
        evaluate_quick_position_exit(**args)



def test_d_tier_is_a_checkpoint_when_runner_conditions_are_confirmed():
    result = evaluate_quick_position_exit(
        current_net_profit=100,
        equity_reference=100,
        selected_tier="D",
        position_direction="BUY",
        runner_evidence={
            "direction": "BUY", "m1_trend": "UP", "m5_trend": "UP",
            "m15_trend": "UP", "current_m1_direction": "UP",
            "m1_structure_triggered": True, "seconds_to_m1_close": 20,
            "protective_stop_confirmed": True,
        },
    )
    assert result["decision"] == "HOLD"
    assert result["reason"] is None
    assert result["runner_continuation_approved"] is True


def test_d_tier_closes_when_runner_conditions_are_not_confirmed():
    result = evaluate_quick_position_exit(
        current_net_profit=100,
        equity_reference=100,
        selected_tier="D",
        runner_evidence=None,
    )
    assert result["decision"] == "CLOSE"
    assert result["reason"] == "POSITION_TIER"
    assert result["runner_continuation_approved"] is False


def test_protective_stop_overrides_d_tier_runner_permission():
    result = evaluate_quick_position_exit(
        current_net_profit=100,
        equity_reference=100,
        selected_tier="D",
        runner_evidence={
            "direction": "BUY", "m1_trend": "UP", "m5_trend": "UP",
            "m15_trend": "UP", "current_m1_direction": "UP",
            "m1_structure_triggered": True, "seconds_to_m1_close": 20,
            "protective_stop_confirmed": True,
        },
        protective_stop_triggered=True,
    )
    assert result["reason"] == "PROTECTIVE_STOP"

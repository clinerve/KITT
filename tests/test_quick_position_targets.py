import pytest

from app.services.quick_position_targets import (
    calculate_quick_position_target_ladder,
    evaluate_quick_profit_trail,
    select_quick_target_tier,
    should_continue_quick_position_beyond_d,
)


def _evidence(**overrides):
    value = {
        "m1_trend": "UP",
        "m5_trend": "UP",
        "m15_trend": "UP",
        "current_m1_direction": "UP",
        "m1_structure_triggered": True,
        "seconds_to_m1_close": 40,
        "protective_stop_confirmed": True,
    }
    value.update(overrides)
    return value


def test_buy_ladder_uses_direct_equity_percentages_and_accounts_for_costs():
    first = calculate_quick_position_target_ladder(
        equity=10_000, entry_price=2_000, direction="BUY", volume=0.1,
        tick_size=0.01, tick_value_per_lot=1.0,
        estimated_round_trip_costs=2,
    )
    doubled = calculate_quick_position_target_ladder(
        equity=20_000, entry_price=2_000, direction="BUY", volume=0.1,
        tick_size=0.01, tick_value_per_lot=1.0,
        estimated_round_trip_costs=2,
    )
    assert first["targets"]["A"]["equity_percent"] == 15
    assert first["targets"]["B"]["equity_percent"] == 25
    assert first["targets"]["C"]["equity_percent"] == 50
    assert first["targets"]["D"]["equity_percent"] == 100
    assert first["targets"]["A"]["net_profit_objective"] == pytest.approx(1_500)
    assert first["targets"]["B"]["net_profit_objective"] == pytest.approx(2_500)
    assert first["targets"]["C"]["net_profit_objective"] == pytest.approx(5_000)
    assert first["targets"]["D"]["net_profit_objective"] == pytest.approx(10_000)
    assert first["targets"]["D"]["gross_profit_objective"] == pytest.approx(10_002)
    assert doubled["targets"]["D"]["net_profit_objective"] == pytest.approx(20_000)
    assert doubled["targets"]["D"]["price"] > first["targets"]["D"]["price"]


def test_lot_size_changes_required_price_distance_not_equity_profit_objective():
    small = calculate_quick_position_target_ladder(
        equity=10_000, entry_price=2_000, direction="BUY", volume=0.01,
        tick_size=0.01, tick_value_per_lot=1.0,
    )
    large = calculate_quick_position_target_ladder(
        equity=10_000, entry_price=2_000, direction="BUY", volume=1.0,
        tick_size=0.01, tick_value_per_lot=1.0,
    )
    assert small["targets"]["A"]["net_profit_objective"] == 1_500
    assert large["targets"]["A"]["net_profit_objective"] == 1_500
    assert small["targets"]["A"]["price"] > large["targets"]["A"]["price"]
    assert small["volume"] == 0.01
    assert large["volume"] == 1.0


def test_sell_ladder_places_targets_below_entry():
    result = calculate_quick_position_target_ladder(
        equity=10_000, entry_price=20_000, direction="SELL", volume=1.0,
        tick_size=0.01, tick_value_per_lot=1.0,
    )
    prices = [result["targets"][tier]["price"] for tier in ("A", "B", "C", "D")]
    assert all(price < 20_000 for price in prices)
    assert prices == sorted(prices, reverse=True)


@pytest.mark.parametrize(
    ("evidence", "expected"),
    [
        (_evidence(seconds_to_m1_close=4), "A"),
        (_evidence(current_m1_direction="DOWN"), "A"),
        (_evidence(m1_trend="SIDEWAYS"), "A"),
        (_evidence(seconds_to_m1_close=20), "C"),
        (_evidence(seconds_to_m1_close=10), "B"),
        (_evidence(seconds_to_m1_close=40), "D"),
    ],
)
def test_target_tier_uses_intrabar_momentum_and_time(evidence, expected):
    assert select_quick_target_tier(direction="BUY", evidence=evidence) == expected


def test_target_tier_requires_higher_timeframe_alignment_and_structure():
    with pytest.raises(ValueError, match="M5/M15 alignment"):
        select_quick_target_tier(
            direction="BUY", evidence=_evidence(m15_trend="SIDEWAYS")
        )
    with pytest.raises(ValueError, match="M5/M15 alignment"):
        select_quick_target_tier(
            direction="BUY", evidence=_evidence(m1_structure_triggered=False)
        )


def test_d_is_a_checkpoint_and_continuation_requires_protective_stop_confirmation():
    assert should_continue_quick_position_beyond_d(
        direction="BUY", evidence=_evidence()
    ) is True
    assert should_continue_quick_position_beyond_d(
        direction="BUY", evidence=_evidence(protective_stop_confirmed=False)
    ) is False
    assert should_continue_quick_position_beyond_d(
        direction="BUY", evidence=_evidence(current_m1_direction="DOWN")
    ) is False
    assert should_continue_quick_position_beyond_d(
        direction="BUY", evidence=_evidence(seconds_to_m1_close=5)
    ) is False
    assert should_continue_quick_position_beyond_d(
        direction="SELL", evidence=_evidence()
    ) is False


def test_target_calculation_rejects_invalid_contract_or_equity_inputs():
    with pytest.raises(ValueError):
        calculate_quick_position_target_ladder(
            equity=0, entry_price=100, direction="BUY", volume=0.1,
            tick_size=0.01, tick_value_per_lot=1,
        )
    with pytest.raises(ValueError):
        calculate_quick_position_target_ladder(
            equity=100, entry_price=0, direction="BUY", volume=0.1,
            tick_size=0.01, tick_value_per_lot=1,
        )

def test_profit_trail_protects_thirty_percent_of_each_positions_peak():
    first = evaluate_quick_profit_trail(current_net_profit=10.0)
    assert first == {
        "peak_net_profit": 10.0,
        "protected_profit_floor": 3.0,
        "trail_activated": True,
        "close_required": False,
    }
    rising = evaluate_quick_profit_trail(
        current_net_profit=14.0, peak_net_profit=first["peak_net_profit"]
    )
    assert rising["peak_net_profit"] == 14.0
    assert rising["protected_profit_floor"] == pytest.approx(4.2)
    assert rising["close_required"] is False
    retraced = evaluate_quick_profit_trail(
        current_net_profit=4.2, peak_net_profit=rising["peak_net_profit"]
    )
    assert retraced["close_required"] is True


def test_profit_trail_is_per_position_and_does_not_activate_on_a_loss():
    losing = evaluate_quick_profit_trail(current_net_profit=0.0, peak_net_profit=0.0)
    assert losing["trail_activated"] is False
    assert losing["close_required"] is False
    independent = evaluate_quick_profit_trail(current_net_profit=2.0, peak_net_profit=10.0)
    assert independent["protected_profit_floor"] == pytest.approx(3.0)
    assert independent["close_required"] is True


def test_profit_trail_rejects_invalid_inputs():
    loss_after_peak = evaluate_quick_profit_trail(current_net_profit=-1.0, peak_net_profit=10.0)
    assert loss_after_peak["close_required"] is True
    with pytest.raises(ValueError):
        evaluate_quick_profit_trail(current_net_profit=float("nan"))
    with pytest.raises(ValueError):
        evaluate_quick_profit_trail(current_net_profit=1.0, protected_fraction=1.0)

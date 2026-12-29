import pytest

from app.services.quick_position_targets import (
    calculate_quick_position_target_ladder,
    select_quick_target_tier,
)


def _evidence(**overrides):
    value = {
        "m1_trend": "UP",
        "m5_trend": "UP",
        "m15_trend": "UP",
        "current_m1_direction": "UP",
        "m1_structure_triggered": True,
        "seconds_to_m1_close": 40,
    }
    value.update(overrides)
    return value


def test_buy_ladder_scales_with_equity_and_accounts_for_costs():
    first = calculate_quick_position_target_ladder(
        equity=10_000, position_target_percent=0.1, entry_price=2_000,
        direction="BUY", volume=0.1, tick_size=0.01,
        tick_value_per_lot=1.0, estimated_round_trip_costs=2,
    )
    doubled = calculate_quick_position_target_ladder(
        equity=20_000, position_target_percent=0.1, entry_price=2_000,
        direction="BUY", volume=0.1, tick_size=0.01,
        tick_value_per_lot=1.0, estimated_round_trip_costs=2,
    )
    assert first["targets"]["A"]["net_profit_objective"] == pytest.approx(2.5)
    assert first["targets"]["D"]["net_profit_objective"] == pytest.approx(10)
    assert first["targets"]["D"]["gross_profit_objective"] == pytest.approx(12)
    assert doubled["targets"]["D"]["net_profit_objective"] == pytest.approx(20)
    assert doubled["targets"]["D"]["price"] > first["targets"]["D"]["price"]


def test_sell_ladder_places_targets_below_entry():
    result = calculate_quick_position_target_ladder(
        equity=10_000, position_target_percent=0.1, entry_price=2_000,
        direction="SELL", volume=0.1, tick_size=0.01,
        tick_value_per_lot=1.0,
    )
    prices = [result["targets"][tier]["price"] for tier in ("A", "B", "C", "D")]
    assert all(price < 2_000 for price in prices)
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


def test_target_calculation_rejects_invalid_contract_or_objective_inputs():
    with pytest.raises(ValueError):
        calculate_quick_position_target_ladder(
            equity=100, position_target_percent=0, entry_price=100,
            direction="BUY", volume=0.1, tick_size=0.01,
            tick_value_per_lot=1,
        )
    with pytest.raises(ValueError):
        calculate_quick_position_target_ladder(
            equity=100, position_target_percent=0.1, entry_price=0,
            direction="BUY", volume=0.1, tick_size=0.01,
            tick_value_per_lot=1,
        )

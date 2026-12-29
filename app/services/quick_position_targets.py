"""Equity-responsive A/B/C/D profit objectives for independent Quick positions.

The caller supplies the agreed per-position equity percentage. This module
never invents a dollar target or changes stop-risk/volume sizing.
"""
from __future__ import annotations

import math
from typing import Any

TIER_FRACTIONS = {"A": 0.25, "B": 0.50, "C": 0.75, "D": 1.00}
TIER_ORDER = ("A", "B", "C", "D")


def _positive(value: Any, name: str, *, allow_zero: bool = False) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number.")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError(f"{name} must be a finite number.") from error
    if not math.isfinite(number) or (number < 0 if allow_zero else number <= 0):
        qualifier = "non-negative" if allow_zero else "positive"
        raise ValueError(f"{name} must be finite and {qualifier}.")
    return number


def calculate_quick_position_target_ladder(
    *,
    equity: float,
    position_target_percent: float,
    entry_price: float,
    direction: str,
    volume: float,
    tick_size: float,
    tick_value_per_lot: float,
    estimated_round_trip_costs: float = 0.0,
) -> dict[str, Any]:
    """Convert an equity-relative net objective into four broker-price targets.

    A/B/C/D represent 25/50/75/100 percent of the position's net objective.
    Costs are added back to each gross price objective, so the requested
    percentage is a net-of-estimated-costs target. Volume and contract metadata
    are inputs from the broker sizing snapshot; this function does not size.
    """
    equity_value = _positive(equity, "equity")
    target_percent = _positive(position_target_percent, "position_target_percent")
    entry = _positive(entry_price, "entry_price")
    position_volume = _positive(volume, "volume")
    tick = _positive(tick_size, "tick_size")
    tick_value = _positive(tick_value_per_lot, "tick_value_per_lot")
    costs = _positive(estimated_round_trip_costs, "estimated_round_trip_costs", allow_zero=True)
    side = str(direction or "").strip().upper()
    if side not in {"BUY", "SELL"}:
        raise ValueError("direction must be BUY or SELL.")

    net_objective = equity_value * target_percent / 100.0
    if not math.isfinite(net_objective) or net_objective <= 0:
        raise ValueError("Equity-relative position objective is invalid.")

    ladder: dict[str, dict[str, float]] = {}
    for tier in TIER_ORDER:
        net_target = net_objective * TIER_FRACTIONS[tier]
        gross_target = net_target + costs
        ticks_required = gross_target / (position_volume * tick_value)
        price_distance = ticks_required * tick
        target_price = entry + price_distance if side == "BUY" else entry - price_distance
        if not math.isfinite(target_price) or target_price <= 0:
            raise ValueError("Calculated target price is invalid for this contract.")
        ladder[tier] = {
            "net_profit_objective": round(net_target, 8),
            "gross_profit_objective": round(gross_target, 8),
            "price": target_price,
        }

    return {
        "equity": equity_value,
        "position_target_percent": target_percent,
        "net_position_objective": round(net_objective, 8),
        "estimated_round_trip_costs": costs,
        "direction": side,
        "volume": position_volume,
        "targets": ladder,
    }


def select_quick_target_tier(*, direction: str, evidence: dict[str, Any]) -> str:
    """Choose an individual position's target from live M1/M5/M15 evidence.

    A is selected when intrabar momentum is weakening or the M1 close is
    imminent. C/D require sustained directional alignment and time for
    continuation. This selects a profit objective; it does not alter the stop.
    """
    side = str(direction or "").strip().upper()
    if side not in {"BUY", "SELL"} or not isinstance(evidence, dict):
        raise ValueError("A valid direction and price-action evidence are required.")
    expected = "UP" if side == "BUY" else "DOWN"
    m5 = str(evidence.get("m5_trend") or "").upper()
    m15 = str(evidence.get("m15_trend") or "").upper()
    m1 = str(evidence.get("m1_trend") or "").upper()
    candle = str(evidence.get("current_m1_direction") or "").upper()
    structure = evidence.get("m1_structure_triggered")
    seconds = _positive(evidence.get("seconds_to_m1_close"), "seconds_to_m1_close", allow_zero=True)

    if m5 != expected or m15 != expected or structure is not True:
        raise ValueError("M5/M15 alignment and an M1 structure trigger are required.")
    if m1 != expected or candle != expected or seconds <= 5:
        return "A"
    if seconds >= 30:
        return "D"
    if seconds >= 15:
        return "C"
    return "B"

"""Direct equity-percentage A/B/C/D profit objectives for Quick positions.

Each tier is a percentage of the account equity itself. Position volume is
independent: it converts the monetary objective into a broker price distance.
This module does not choose lot size or alter stop-risk.
"""
from __future__ import annotations

import math
from typing import Any

TIER_EQUITY_PERCENTAGES = {"A": 15.0, "B": 25.0, "C": 50.0, "D": 100.0}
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
    entry_price: float,
    direction: str,
    volume: float,
    tick_size: float,
    tick_value_per_lot: float,
    estimated_round_trip_costs: float = 0.0,
) -> dict[str, Any]:
    """Convert direct equity-percentage profit objectives into broker prices.

    A/B/C/D are 15/25/50/100 percent of account equity, respectively.
    Volume is solely the position's broker lot size and determines the price
    distance required to reach each monetary objective. Estimated round-trip
    costs are added to each tier's gross price objective.
    """
    equity_value = _positive(equity, "equity")
    entry = _positive(entry_price, "entry_price")
    position_volume = _positive(volume, "volume")
    tick = _positive(tick_size, "tick_size")
    tick_value = _positive(tick_value_per_lot, "tick_value_per_lot")
    costs = _positive(estimated_round_trip_costs, "estimated_round_trip_costs", allow_zero=True)
    side = str(direction or "").strip().upper()
    if side not in {"BUY", "SELL"}:
        raise ValueError("direction must be BUY or SELL.")

    ladder: dict[str, dict[str, float]] = {}
    for tier in TIER_ORDER:
        equity_percent = TIER_EQUITY_PERCENTAGES[tier]
        net_target = equity_value * equity_percent / 100.0
        gross_target = net_target + costs
        ticks_required = gross_target / (position_volume * tick_value)
        price_distance = ticks_required * tick
        target_price = entry + price_distance if side == "BUY" else entry - price_distance
        if not math.isfinite(target_price) or target_price <= 0:
            raise ValueError("Calculated target price is invalid for this contract.")
        ladder[tier] = {
            "equity_percent": equity_percent,
            "net_profit_objective": round(net_target, 8),
            "gross_profit_objective": round(gross_target, 8),
            "price": target_price,
        }

    return {
        "equity": equity_value,
        "direction": side,
        "volume": position_volume,
        "estimated_round_trip_costs": costs,
        "targets": ladder,
    }


def select_quick_target_tier(*, direction: str, evidence: dict[str, Any]) -> str:
    """Choose a target tier from live M1/M5/M15 price-action evidence."""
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


def should_continue_quick_position_beyond_d(
    *, direction: str, evidence: dict[str, Any]
) -> bool:
    """Treat D as a profit checkpoint, not an unconditional forced close.

    A position may continue beyond D only while all three timeframes and the
    forming M1 candle remain aligned, the M1 structure trigger remains valid,
    and more than five seconds remain in the candle. The caller must retain or
    advance a broker-confirmed protective stop before allowing the runner.
    """
    side = str(direction or "").strip().upper()
    if side not in {"BUY", "SELL"} or not isinstance(evidence, dict):
        return False
    expected = "UP" if side == "BUY" else "DOWN"
    try:
        seconds = _positive(
            evidence.get("seconds_to_m1_close"),
            "seconds_to_m1_close",
            allow_zero=True,
        )
    except ValueError:
        return False
    return (
        str(evidence.get("m1_trend") or "").upper() == expected
        and str(evidence.get("m5_trend") or "").upper() == expected
        and str(evidence.get("m15_trend") or "").upper() == expected
        and str(evidence.get("current_m1_direction") or "").upper() == expected
        and evidence.get("m1_structure_triggered") is True
        and seconds > 5
        and evidence.get("protective_stop_confirmed") is True
    )

def evaluate_quick_profit_trail(
    *, current_net_profit: float, peak_net_profit: float = 0.0,
    protected_fraction: float = 0.30,
) -> dict[str, float | bool]:
    """Track a per-position peak and protect a fraction of its peak net profit.

    The caller must supply position-level floating P/L after attributable
    commission, swap, fees and estimated exit costs. A new peak raises the
    protected floor. A position is eligible for a close when its current net
    profit retraces to or below that floor after the trail has activated.
    """
    try:
        current = float(current_net_profit)
        if isinstance(current_net_profit, bool) or not math.isfinite(current):
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        raise ValueError("current_net_profit must be a finite number.")
    peak = _positive(peak_net_profit, "peak_net_profit", allow_zero=True)
    fraction = _positive(protected_fraction, "protected_fraction")
    if fraction >= 1:
        raise ValueError("protected_fraction must be greater than zero and less than one.")
    updated_peak = max(peak, current)
    protected_floor = updated_peak * fraction
    activated = updated_peak > 0
    return {
        "peak_net_profit": round(updated_peak, 8),
        "protected_profit_floor": round(protected_floor, 8),
        "trail_activated": activated,
        "close_required": bool(activated and current <= protected_floor),
    }

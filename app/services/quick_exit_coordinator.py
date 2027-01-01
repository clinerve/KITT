"""Single-decision policy for Quick Trading position exits.

This module is deliberately side-effect free: it never queues broker commands.
Callers must provide a reconciled, fresh position snapshot and persist the
returned peak before any later evaluation. Broker execution remains a separate,
explicitly gated responsibility.
"""
from __future__ import annotations

import math
from typing import Any

from app.services.quick_position_targets import (
    TIER_EQUITY_PERCENTAGES,
    evaluate_quick_profit_trail,
    should_continue_quick_position_beyond_d,
)


EXIT_PRIORITY = (
    "PROTECTIVE_STOP",
    "SESSION_TARGET",
    "SESSION_DEADLINE",
    "POSITION_TIER",
    "PROFIT_TRAIL",
)


def _finite(value: Any, name: str, *, allow_zero: bool = True) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number.")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError(f"{name} must be a finite number.") from error
    if not math.isfinite(result) or (result < 0 if allow_zero else result <= 0):
        raise ValueError(f"{name} is outside its permitted range.")
    return result


def evaluate_quick_position_exit(
    *,
    current_net_profit: float,
    peak_net_profit: float = 0.0,
    equity_reference: float,
    selected_tier: str | None = None,
    trailing_enabled: bool = False,
    protective_stop_triggered: bool = False,
    session_target_reached: bool = False,
    session_deadline_reached: bool = False,
    position_direction: str | None = None,
    runner_evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return exactly one exit decision and the next per-position peak.

    Priority is deterministic. Protective stops and session-level liquidation
    override strategy profit objectives. A/B/C/D thresholds are direct
    percentages of the immutable session-start equity, evaluated per position.
    The optional 30% trail is evaluated only after the selected tier check.
    """
    current = float(current_net_profit)
    if isinstance(current_net_profit, bool) or not math.isfinite(current):
        raise ValueError("current_net_profit must be a finite number.")
    peak = _finite(peak_net_profit, "peak_net_profit")
    equity = _finite(equity_reference, "equity_reference", allow_zero=False)
    if not isinstance(trailing_enabled, bool):
        raise ValueError("trailing_enabled must be boolean.")
    for name, flag in (
        ("protective_stop_triggered", protective_stop_triggered),
        ("session_target_reached", session_target_reached),
        ("session_deadline_reached", session_deadline_reached),
    ):
        if not isinstance(flag, bool):
            raise ValueError(f"{name} must be boolean.")

    runner_approved = (
        selected_tier is not None
        and str(selected_tier).upper() == "D"
        and isinstance(runner_evidence, dict)
        and str(position_direction or "").upper() in {"BUY", "SELL"}
        and should_continue_quick_position_beyond_d(
            direction=str(position_direction).upper(),
            evidence=runner_evidence,
        )
    )
    tier = None if selected_tier is None else str(selected_tier).upper()
    if tier is not None and tier not in TIER_EQUITY_PERCENTAGES:
        raise ValueError("selected_tier must be A, B, C, D, or None.")

    # Persist a monotonically increasing peak even when a higher-priority
    # session/protective condition determines the exit reason.
    updated_peak = max(peak, current, 0.0)
    trail = evaluate_quick_profit_trail(
        current_net_profit=current,
        peak_net_profit=updated_peak,
    ) if trailing_enabled else {
        "peak_net_profit": round(updated_peak, 8),
        "protected_profit_floor": 0.0,
        "trail_activated": False,
        "close_required": False,
    }

    decision = "HOLD"
    reason = None
    target = None
    if protective_stop_triggered:
        decision, reason = "CLOSE", "PROTECTIVE_STOP"
    elif session_target_reached:
        decision, reason = "CLOSE", "SESSION_TARGET"
    elif session_deadline_reached:
        decision, reason = "CLOSE", "SESSION_DEADLINE"
    elif tier is not None:
        target = equity * TIER_EQUITY_PERCENTAGES[tier] / 100.0
        if current >= target:
            if tier == "D" and runner_approved:
                decision, reason = "HOLD", None
            else:
                decision, reason = "CLOSE", "POSITION_TIER"
    if decision == "HOLD" and trailing_enabled and trail["close_required"]:
        decision, reason = "CLOSE", "PROFIT_TRAIL"

    return {
        "decision": decision,
        "reason": reason,
        "selected_tier": tier,
        "tier_profit_threshold": round(target, 8) if target is not None else None,
        "current_net_profit": round(current, 8),
        "peak_net_profit": trail["peak_net_profit"],
        "protected_profit_floor": trail["protected_profit_floor"],
        "trailing_enabled": trailing_enabled,
        "runner_continuation_approved": bool(tier == "D" and runner_approved and current >= (target or math.inf)),
        "trail_activated": trail["trail_activated"],
        "priority": EXIT_PRIORITY,
        "broker_command_queued": False,
    }

from __future__ import annotations

from typing import Any


def assess_setup_context(
    setup: dict[str, Any],
    research: dict[str, Any],
    price_action: dict[str, Any],
) -> dict[str, Any]:
    """Cross-check a setup candidate against independent research context.

    This is a descriptive research gate. It does not create an order, predict
    an outcome, or modify the underlying strategy's score or lifecycle.
    """
    if not isinstance(setup, dict) or not isinstance(research, dict) or not isinstance(price_action, dict):
        raise ValueError("setup, research and price_action must be objects.")

    direction = str(setup.get("direction") or "WAIT").upper()
    if direction not in {"BUY", "SELL"} or str(setup.get("status") or "").upper() != "PENDING":
        return {
            "status": "no_candidate",
            "direction": direction,
            "aligned_components": [],
            "conflicts": [],
            "missing_components": [],
            "reasons": ["The strategy engine has not produced a pending research candidate."],
            "research_only": True,
            "execution_enabled": False,
        }

    expected = "bullish" if direction == "BUY" else "bearish"
    evidence_inputs = research.get("evidence_inputs") or {}
    structure = research.get("structure") or {}
    price_structure = price_action.get("structure") or {}
    multi_timeframe = research.get("multi_timeframe") or {}
    context_agreement = str(
        evidence_inputs.get("context_timeframe_agreement")
        or multi_timeframe.get("agreement")
        or "unknown"
    ).lower()

    observations = {
        "primary_trend": str(evidence_inputs.get("primary_trend") or "unknown").lower(),
        "primary_structure": str(structure.get("direction") or "unknown").lower(),
        "confirmed_bar_structure": str(price_structure.get("direction") or "unknown").lower(),
        "higher_timeframe_context": context_agreement,
    }
    aligned = [name for name, value in observations.items() if value == expected]
    conflicts = [name for name, value in observations.items()
                 if value in {"bullish", "bearish"} and value != expected]
    missing = [name for name, value in observations.items()
               if value not in {"bullish", "bearish"}]

    if conflicts:
        status = "conflicting_evidence"
        reasons = [
            f"{name.replace('_', ' ')} conflicts with the {expected} candidate."
            for name in conflicts
        ]
    elif not missing and len(aligned) == len(observations):
        status = "context_aligned"
        reasons = [
            "Primary trend, research structure, confirmed-bar structure and higher-timeframe context agree.",
            "Alignment is descriptive evidence, not a probability or guarantee.",
        ]
    else:
        status = "insufficient_context"
        reasons = [
            f"{name.replace('_', ' ')} is unavailable or not directional."
            for name in missing
        ]

    return {
        "status": status,
        "direction": direction,
        "expected_context": expected,
        "observations": observations,
        "aligned_components": aligned,
        "conflicts": conflicts,
        "missing_components": missing,
        "reasons": reasons,
        "research_only": True,
        "execution_enabled": False,
        "policy": "Context assessment never changes the strategy score, setup lifecycle or execution state.",
    }

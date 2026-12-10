from collections import defaultdict
from math import isfinite
from typing import Any


FEEDBACK_ENGINE_VERSION = "1.0.0"
MINIMUM_SAMPLE_SIZE = 20


def _number(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
        return result if isfinite(result) else default
    except (TypeError, ValueError):
        return default


def _classify_performance(
    observations: int,
    win_rate: float,
    average_net_pnl: float,
    total_net_pnl: float,
) -> tuple[str, str]:
    if observations < MINIMUM_SAMPLE_SIZE:
        return (
            "insufficient_evidence",
            "Collect more historical observations before judging this segment.",
        )

    if average_net_pnl < 0 and win_rate < 0.40:
        return (
            "weak_segment",
            "This segment has negative average net P/L and a low win rate.",
        )

    if average_net_pnl < 0:
        return (
            "negative_expectancy",
            "This segment has negative average net P/L. Review its entry and exit decisions.",
        )

    if total_net_pnl > 0 and average_net_pnl > 0:
        return (
            "positive_historical_segment",
            "This segment has positive historical results. Continue monitoring it.",
        )

    return (
        "mixed_results",
        "Results are mixed. More observations are needed before drawing conclusions.",
    )


def analyse_learning_records(
    records: list[dict],
    minimum_sample_size: int = MINIMUM_SAMPLE_SIZE,
) -> dict:
    if minimum_sample_size < 2:
        raise ValueError("minimum_sample_size must be at least 2")

    groups = defaultdict(list)

    for record in records:
        symbol = str(record.get("symbol", "UNKNOWN")).upper()
        timeframe = str(record.get("timeframe", "UNKNOWN")).upper()
        side = str(record.get("side", "UNKNOWN")).lower()

        groups[(symbol, timeframe, side)].append(record)

    findings = []

    for (symbol, timeframe, side), group in groups.items():
        pnls = [_number(item.get("net_pnl")) for item in group]
        count = len(pnls)

        wins = sum(1 for value in pnls if value > 0)
        losses = sum(1 for value in pnls if value < 0)
        breakeven = count - wins - losses

        total_net_pnl = sum(pnls)
        average_net_pnl = total_net_pnl / count if count else 0.0
        win_rate = wins / count if count else 0.0

        gross_profit = sum(value for value in pnls if value > 0)
        gross_loss = abs(sum(value for value in pnls if value < 0))

        profit_factor = (
            gross_profit / gross_loss
            if gross_loss > 0
            else None
        )

        status, explanation = _classify_performance(
            observations=count,
            win_rate=win_rate,
            average_net_pnl=average_net_pnl,
            total_net_pnl=total_net_pnl,
        )

        # Apply the caller's sample threshold rather than assuming
        # the module default.
        if count < minimum_sample_size:
            status = "insufficient_evidence"
            explanation = (
                "This segment has not reached the configured minimum "
                "sample size."
            )

        exit_counts = defaultdict(int)
        for item in group:
            exit_counts[str(item.get("exit_reason", "unknown"))] += 1

        findings.append({
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "observations": count,
            "wins": wins,
            "losses": losses,
            "breakeven": breakeven,
            "win_rate": round(win_rate, 6),
            "average_net_pnl": round(average_net_pnl, 8),
            "total_net_pnl": round(total_net_pnl, 8),
            "profit_factor": (
                round(profit_factor, 6)
                if profit_factor is not None
                else None
            ),
            "exit_distribution": dict(exit_counts),
            "status": status,
            "explanation": explanation,
        })

    findings.sort(
        key=lambda item: (
            item["observations"] >= minimum_sample_size,
            item["average_net_pnl"],
            item["observations"],
        )
    )

    sufficiently_sampled = [
        item for item in findings
        if item["observations"] >= minimum_sample_size
    ]

    weak_segments = [
        item for item in sufficiently_sampled
        if item["status"] in {
            "weak_segment",
            "negative_expectancy",
        }
    ]

    return {
        "engine_version": FEEDBACK_ENGINE_VERSION,
        "minimum_sample_size": minimum_sample_size,
        "segments_analysed": len(findings),
        "sufficiently_sampled_segments": len(sufficiently_sampled),
        "weak_segments": len(weak_segments),
        "findings": findings,
        "diagnostics": {
            "status": (
                "evidence_available"
                if sufficiently_sampled
                else "collecting_evidence"
            ),
            "message": (
                "Historical segments have enough observations for review."
                if sufficiently_sampled
                else "More historical observations are required."
            ),
        },
        "automation_status": "no_automatic_strategy_changes",
    }
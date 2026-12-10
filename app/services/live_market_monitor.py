from __future__ import annotations

from typing import Any

from app.services.market_snapshot import build_market_snapshot
from app.services.research_pipeline import run_research_cycle
from app.services.setup_engine import generate_setup


SUPPORTED_SYMBOLS = {"EURUSD", "XAUUSD"}
SUPPORTED_TIMEFRAMES = {"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"}


def scan_live_market(
    symbol: str,
    timeframe: str,
    limit: int = 500,
) -> dict[str, Any]:
    """Run a freshness-gated, research-only scan against the latest provider feed."""
    symbol = str(symbol or "").strip().upper()
    timeframe = str(timeframe or "").strip().upper()
    if symbol not in SUPPORTED_SYMBOLS:
        raise ValueError("Unsupported instrument.")
    if timeframe not in SUPPORTED_TIMEFRAMES:
        raise ValueError("Unsupported timeframe.")
    limit = max(100, min(int(limit), 2000))

    snapshot = build_market_snapshot(symbol, timeframe, limit)
    quality = snapshot.get("quality") or {}
    blockers = []

    if snapshot.get("snapshot_status") != "available":
        blockers.append(
            f"Market snapshot is {snapshot.get('snapshot_status', 'unknown')}; fresh candles are required."
        )
    if snapshot.get("provider_status") != "healthy":
        blockers.append(
            f"Provider status is {snapshot.get('provider_status', 'unknown')}; a healthy recent provider check is required."
        )
    if quality.get("status") == "failed" or quality.get("errors"):
        blockers.append("Candle integrity checks failed.")

    if blockers:
        return {
            "status": "blocked",
            "symbol": symbol,
            "timeframe": timeframe,
            "snapshot": snapshot,
            "research": None,
            "setup": None,
            "blockers": blockers,
            "execution_policy": {
                "research_only": True,
                "broker_orders_enabled": False,
                "automatic_position_opening": False,
            },
        }

    research = run_research_cycle(
        symbol=symbol,
        timeframe=timeframe,
        limit=limit,
    )
    setup = generate_setup(
        symbol=symbol,
        timeframe=timeframe,
        limit=limit,
    )
    warnings = list(quality.get("warnings") or [])
    if snapshot.get("provider_status") == "warning":
        warnings.append("Provider reported a warning.")
    if research.get("status") != "completed":
        warnings.append(
            f"Research cycle status: {research.get('status', 'unknown')}."
        )

    return {
        "status": "completed_with_warnings" if warnings else "completed",
        "symbol": symbol,
        "timeframe": timeframe,
        "snapshot": snapshot,
        "research": research,
        "setup": setup,
        "warnings": warnings,
        "blockers": [],
        "execution_policy": {
            "research_only": True,
            "broker_orders_enabled": False,
            "automatic_position_opening": False,
        },
    }

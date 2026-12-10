from __future__ import annotations

from typing import Any

from app.services.market_snapshot import build_market_snapshot
from app.services.live_price_action import analyse_live_price_action
from app.services.market_data import get_market_data
from app.services.setup_context_assessment import assess_setup_context
from app.services.research_pipeline import run_research_cycle
from app.services.setup_engine import generate_setup


SUPPORTED_SYMBOLS = {"EURUSD", "XAUUSD"}
SUPPORTED_TIMEFRAMES = {"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"}


def scan_live_market(
    symbol: str,
    timeframe: str,
    limit: int = 500,
    source: str | None = None,
) -> dict[str, Any]:
    """Run a freshness-gated, research-only scan against the latest provider feed."""
    symbol = str(symbol or "").strip().upper()
    timeframe = str(timeframe or "").strip().upper()
    if symbol not in SUPPORTED_SYMBOLS:
        raise ValueError("Unsupported instrument.")
    if timeframe not in SUPPORTED_TIMEFRAMES:
        raise ValueError("Unsupported timeframe.")
    limit = max(100, min(int(limit), 2000))

    if source is not None and (not source.strip() or len(source) > 200):
        raise ValueError("Selected market-data source is invalid.")
    source = source.strip() if source else None
    snapshot = build_market_snapshot(symbol, timeframe, limit, closed_only=True, source=source)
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
    if snapshot.get("latest_candle_is_closed") is not True:
        blockers.append("No explicitly confirmed closed candle is available for research.")
    if quality.get("status") == "failed" or quality.get("errors"):
        blockers.append("Candle integrity checks failed.")
    if source is None and quality.get("source_count", 0) > 1:
        blockers.append("Multiple market-data sources are present; select one source explicitly before research.")
    if source is not None and snapshot.get("data_source") != source:
        blockers.append("The selected market-data source does not match the candles returned by the snapshot.")

    # Research must not proceed on structurally ambiguous or stale candles.
    # Gaps, duplicates and ordering defects can distort indicators and replay.
    if quality.get("stale") or snapshot.get("snapshot_status") == "stale":
        blockers.append("Latest candle data is stale; refresh the provider feed before research.")
    if quality.get("duplicate_count", 0):
        blockers.append("Duplicate candle timestamps detected; repair the dataset before research.")
    if quality.get("out_of_order"):
        blockers.append("Candle timestamps are out of order; repair the dataset before research.")
    if quality.get("possible_gap_count", 0):
        blockers.append("Possible candle gaps detected; recover missing history before research.")
    if quality.get("future_timestamp_count", 0):
        blockers.append("Future-dated candles detected; reject the dataset before research.")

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
        closed_only=True,
        source=source,
    )
    setup = generate_setup(
        symbol=symbol,
        timeframe=timeframe,
        limit=limit,
        closed_only=True,
        source=source,
    )
    candles = get_market_data(
        symbol=symbol, timeframe=timeframe, limit=limit,
        closed_only=True,
        source=source,
    )
    try:
        price_action = analyse_live_price_action(candles, latest_bar_closed_verified=True)
    except (TypeError, ValueError, KeyError) as exc:
        price_action = {
            "status": "invalid_data",
            "error": str(exc)[:200],
            "controls": {"broker_execution": False},
        }
    setup_context = assess_setup_context(setup, research, price_action)
    warnings = list(quality.get("warnings") or [])
    if price_action.get("status") in {"partial", "invalid_data", "insufficient_data"}:
        warnings.append(f"Price-action analysis status: {price_action.get('status')}.")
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
        "source": snapshot.get("data_source"),
        "snapshot": snapshot,
        "research": research,
        "price_action": price_action,
        "setup": setup,
        "setup_context": setup_context,
        "setup_assessment": {
            "status": "confirmed_research_only",
            "latest_bar_closed_verified": True,
            "reason": (
                "Research, multi-timeframe context, setup calculations and price-action "
                "analysis used only provider candles explicitly marked closed."
            ),
        },
        "warnings": warnings,
        "blockers": [],
        "execution_policy": {
            "research_only": True,
            "broker_orders_enabled": False,
            "automatic_position_opening": False,
        },
    }

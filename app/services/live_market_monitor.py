from __future__ import annotations

from typing import Any

from app.services.market_snapshot import build_market_snapshot
from app.services.live_price_action import analyse_live_price_action
from app.services.market_data import get_market_data
from app.services.setup_context_assessment import assess_setup_context
from app.services.research_pipeline import run_research_cycle
from app.services.setup_engine import generate_setup
from app.services.scan_deduplication import (
    claim_research_scan,
    complete_research_scan,
    fail_research_scan,
)


SUPPORTED_SYMBOLS = {"EURUSD", "XAUUSD"}
SUPPORTED_TIMEFRAMES = {"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"}


def _provider_warning_is_gap_only(snapshot: dict[str, Any]) -> bool:
    if snapshot.get("provider_status") != "warning":
        return False
    details = snapshot.get("provider_details") or {}
    quality = details.get("quality") or {}
    warnings = quality.get("warnings") or []
    errors = quality.get("errors") or []
    return bool(warnings) and not errors and all("possible candle gaps detected" in str(item).lower() for item in warnings)


def _blocked(symbol: str, timeframe: str, snapshot: dict, blockers: list[str]) -> dict[str, Any]:
    return {
        "status": "blocked",
        "symbol": symbol,
        "timeframe": timeframe,
        "source": snapshot.get("data_source"),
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


def _execute_research_scan(
    symbol: str,
    timeframe: str,
    limit: int,
    source: str,
    snapshot: dict,
    candle_timestamp: str,
) -> dict[str, Any]:
    research = run_research_cycle(
        symbol=symbol,
        timeframe=timeframe,
        limit=limit,
        closed_only=True,
        source=source,
        through_timestamp=candle_timestamp,
    )
    setup = generate_setup(
        symbol=symbol,
        timeframe=timeframe,
        limit=limit,
        closed_only=True,
        source=source,
        through_timestamp=candle_timestamp,
    )
    candles = get_market_data(
        symbol=symbol,
        timeframe=timeframe,
        limit=limit,
        closed_only=True,
        source=source,
        through_timestamp=candle_timestamp,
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
    quality = snapshot.get("quality") or {}
    warnings = list(quality.get("warnings") or [])
    if price_action.get("status") in {"partial", "invalid_data", "insufficient_data"}:
        warnings.append(f"Price-action analysis status: {price_action.get('status')}.")
    if snapshot.get("provider_status") == "warning":
        warnings.append("Provider reported a warning.")
    if research.get("status") != "completed":
        warnings.append(f"Research cycle status: {research.get('status', 'unknown')}.")

    return {
        "status": "completed_with_warnings" if warnings else "completed",
        "symbol": symbol,
        "timeframe": timeframe,
        "source": source,
        "candle_timestamp": (snapshot.get("latest_candle") or {}).get("timestamp"),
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


def scan_live_market(
    symbol: str,
    timeframe: str,
    limit: int = 500,
    source: str | None = None,
) -> dict[str, Any]:
    """Run one research scan per source/instrument/timeframe/closed-candle identity."""
    symbol = str(symbol or "").strip().upper()
    timeframe = str(timeframe or "").strip().upper()
    if symbol not in SUPPORTED_SYMBOLS:
        raise ValueError("Unsupported instrument.")
    if timeframe not in SUPPORTED_TIMEFRAMES:
        raise ValueError("Unsupported timeframe.")
    limit = max(100, min(int(limit), 2000))

    if source is not None and (not source.strip() or len(source) > 200):
        raise ValueError("Selected market-data source is invalid.")
    requested_source = source.strip() if source else None
    if requested_source is not None and not requested_source.startswith("mt5_ea:"):
        raise ValueError(
            "KITT market intelligence accepts only authenticated MT5 EA bridge sources."
        )

    snapshot = build_market_snapshot(
        symbol, timeframe, limit,
        closed_only=True,
        source=requested_source,
    )
    quality = snapshot.get("quality") or {}
    blockers = []

    if not str(snapshot.get("data_source") or "").startswith("mt5_ea:"):
        blockers.append(
            "No authenticated MT5 EA candle source is available; "
            "external and imported feeds are ineligible."
        )
    if snapshot.get("snapshot_status") != "available":
        blockers.append(
            f"Market snapshot is {snapshot.get('snapshot_status', 'unknown')}; fresh candles are required."
        )
    if snapshot.get("latest_candle_is_closed") is not True:
        blockers.append("No explicitly confirmed closed candle is available for research.")
    if quality.get("status") == "failed" or quality.get("errors"):
        blockers.append("Candle integrity checks failed.")
    if requested_source is None and quality.get("source_count", 0) > 1:
        blockers.append("Multiple market-data sources are present; select one source explicitly before research.")
    if requested_source is not None and snapshot.get("data_source") != requested_source:
        blockers.append("The selected market-data source does not match the candles returned by the snapshot.")

    if quality.get("stale") or snapshot.get("snapshot_status") == "stale":
        blockers.append("Latest candle data is stale; refresh the provider feed before research.")
    if quality.get("duplicate_count", 0):
        blockers.append("Duplicate candle timestamps detected; repair the dataset before research.")
    if quality.get("out_of_order"):
        blockers.append("Candle timestamps are out of order; repair the dataset before research.")
    if quality.get("future_timestamp_count", 0):
        blockers.append("Future-dated candles detected; reject the dataset before research.")

    if blockers:
        return _blocked(symbol, timeframe, snapshot, blockers)

    effective_source = requested_source or snapshot.get("data_source")
    if not isinstance(effective_source, str) or not effective_source.strip():
        return _blocked(
            symbol, timeframe, snapshot,
            ["The latest closed candles have no identifiable data source; research is blocked."],
        )

    # Re-read the snapshot with the exact source so provider health cannot be
    # inherited from another feed when the caller did not specify a source.
    initial_candle_timestamp = (snapshot.get("latest_candle") or {}).get("timestamp")
    if requested_source is None:
        snapshot = build_market_snapshot(
            symbol, timeframe, limit,
            closed_only=True,
            source=effective_source,
        )
        quality = snapshot.get("quality") or {}
        if snapshot.get("data_source") != effective_source:
            return _blocked(
                symbol, timeframe, snapshot,
                ["The selected data source changed during scan preparation; retry after feed synchronization."],
            )
        if (snapshot.get("latest_candle") or {}).get("timestamp") != initial_candle_timestamp:
            return _blocked(
                symbol, timeframe, snapshot,
                ["A newer candle arrived while the scan was being prepared; retry against the new closed candle."],
            )
        if snapshot.get("snapshot_status") != "available":
            return _blocked(
                symbol, timeframe, snapshot,
                [f"Selected source snapshot is {snapshot.get('snapshot_status', 'unknown')}; fresh candles are required."],
            )
        if snapshot.get("provider_status") != "healthy" and not _provider_warning_is_gap_only(snapshot):
            return _blocked(
                symbol, timeframe, snapshot,
                [f"Selected source provider status is {snapshot.get('provider_status', 'unknown')}; a healthy recent provider check is required."],
            )
        if snapshot.get("latest_candle_is_closed") is not True or quality.get("status") == "failed" or quality.get("errors"):
            return _blocked(
                symbol, timeframe, snapshot,
                ["Selected-source candle finality or integrity validation failed."],
            )
        if quality.get("duplicate_count", 0) or quality.get("out_of_order") or quality.get("future_timestamp_count", 0) or quality.get("stale"):
            return _blocked(
                symbol, timeframe, snapshot,
                ["Selected-source candle history failed freshness or continuity checks."],
            )

    if snapshot.get("provider_status") != "healthy" and not _provider_warning_is_gap_only(snapshot):
        return _blocked(
            symbol, timeframe, snapshot,
            [f"Provider status is {snapshot.get('provider_status', 'unknown')}; a healthy recent provider check is required."],
        )

    latest = snapshot.get("latest_candle") or {}
    candle_timestamp = latest.get("timestamp")
    if not isinstance(candle_timestamp, str) or not candle_timestamp.strip():
        return _blocked(
            symbol, timeframe, snapshot,
            ["The latest closed candle has no valid timestamp; idempotent scanning cannot proceed."],
        )

    claim = claim_research_scan(
        source=effective_source,
        symbol=symbol,
        timeframe=timeframe,
        candle_timestamp=candle_timestamp,
    )
    if not claim["claimed"]:
        if claim["state"] == "completed":
            return {
                "status": "already_processed",
                "deduplicated": True,
                "symbol": symbol,
                "timeframe": timeframe,
                "source": effective_source,
                "candle_timestamp": candle_timestamp,
                "scan_id": claim["scan_id"],
                "original_result": claim.get("result"),
                "execution_policy": {
                    "research_only": True,
                    "broker_orders_enabled": False,
                    "automatic_position_opening": False,
                },
            }
        return {
            "status": "scan_in_progress",
            "deduplicated": True,
            "symbol": symbol,
            "timeframe": timeframe,
            "source": effective_source,
            "candle_timestamp": candle_timestamp,
            "scan_id": claim["scan_id"],
            "execution_policy": {
                "research_only": True,
                "broker_orders_enabled": False,
                "automatic_position_opening": False,
            },
        }

    try:
        result = _execute_research_scan(
            symbol=symbol,
            timeframe=timeframe,
            limit=limit,
            source=effective_source,
            snapshot=snapshot,
            candle_timestamp=candle_timestamp,
        )
        result["scan"] = {
            "scan_id": claim["scan_id"],
            "attempt": claim["attempts"],
            "deduplicated": False,
            "candle_timestamp": candle_timestamp,
        }
        complete_research_scan(claim["scan_id"], claim["lease_token"], result)
        return result
    except Exception as exc:
        fail_research_scan(claim["scan_id"], claim["lease_token"], str(exc))
        raise

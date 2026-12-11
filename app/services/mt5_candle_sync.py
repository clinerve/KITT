"""Validate and import closed MT5 candles into KITT's shared market dataset."""
from __future__ import annotations

import csv
import io
import time
from datetime import datetime, timezone
from typing import Any

from app.services.data_quality import inspect_candles
from app.services.live_market_feed import _normalise_candles
from app.services.market_data import import_market_csv
from app.services.feed_monitor import record_feed_result
from app.services.market_data import get_market_data
from app.services.live_market_monitor import scan_live_market
from app.services.demo_pending_queue import dispatch_research_setup_to_demo_if_enabled
from app.services.quick_demo_runtime import process_active_quick_demo_sessions
from app.services.demo_position_monitor import monitor_current_demo_account_positions
from app.services.learning import record_unobserved_demo_positions

SUPPORTED_TIMEFRAMES = {
    "M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"
}


def _csv_content(candles: list[dict[str, Any]]) -> str:
    output = io.StringIO()
    writer = csv.DictWriter(
        output,
        fieldnames=("timestamp", "open", "high", "low", "close", "volume", "is_closed"),
    )
    writer.writeheader()
    writer.writerows(candles)
    return output.getvalue()


def sync_mt5_candle_batches(
    broker: str,
    account_id: str,
    batches: list[Any],
) -> dict[str, Any]:
    """Import closed candles only; invalid batches are isolated and never repaired."""
    source = f"mt5_bridge:{broker.lower()}:{account_id}"
    results: list[dict[str, Any]] = []

    for batch in batches:
        symbol = batch.symbol
        timeframe = batch.timeframe
        try:
            if symbol not in {"EURUSD", "XAUUSD"}:
                raise ValueError("Unsupported canonical instrument.")
            if timeframe not in SUPPORTED_TIMEFRAMES:
                raise ValueError("Unsupported timeframe.")
            if len(batch.candles) < 30 or len(batch.candles) > 500:
                raise ValueError("Each candle batch must contain 30 to 500 records.")

            raw = [
                {
                    "timestamp": item.timestamp,
                    "open": item.open,
                    "high": item.high,
                    "low": item.low,
                    "close": item.close,
                    "volume": item.volume,
                    "is_closed": True,
                }
                for item in batch.candles
            ]
            candles = _normalise_candles(raw)
            timestamps = [datetime.fromisoformat(item["timestamp"]) for item in candles]
            if any(item.timestamp is None for item in batch.candles):
                raise ValueError("Candle timestamp is missing.")
            if any(right <= left for left, right in zip(timestamps, timestamps[1:])):
                raise ValueError("MT5 candles must be strictly chronological with no duplicates.")
            if any(item.timestamp() > time.time() + 60 for item in timestamps):
                raise ValueError("MT5 candle timestamps cannot be in the future.")

            quality = inspect_candles(candles, timeframe)
            if quality["status"] == "failed":
                raise ValueError("Candle integrity validation failed: " + "; ".join(quality["errors"][:5]))

            imported = import_market_csv(
                content=_csv_content(candles),
                symbol=symbol,
                timeframe=timeframe,
                source=source,
            )
            latest_timestamp = candles[-1]["timestamp"]
            feed_status = "warning" if quality["warnings"] else "healthy"
            record_feed_result(
                provider="mt5_bridge",
                symbol=symbol,
                timeframe=timeframe,
                status=feed_status,
                received_count=len(candles),
                latest_timestamp=latest_timestamp,
                message="Closed MT5 candles synchronized into KITT market data.",
                details={"source": source, "quality": quality},
            )
            demo_runtime = None
            if timeframe == "M1":
                try:
                    # Update and close virtual positions before scanning/dispatching
                    # new setups so a target/deadline cannot be crossed by one
                    # extra entry in the same candle cycle.
                    demo_monitor = monitor_current_demo_account_positions(source=source)
                    quick_sessions = process_active_quick_demo_sessions(source=source)
                    demo_learning = record_unobserved_demo_positions(limit=500)
                    demo_runtime = {
                        "monitor": demo_monitor,
                        "quick_sessions": quick_sessions,
                        "learning": demo_learning,
                        "source": source,
                        "mode": "INTERNAL_DEMO_ONLY",
                        "broker_orders_enabled": False,
                    }
                except Exception as demo_error:
                    demo_runtime = {
                        "status": "error",
                        "error": str(demo_error)[:300],
                        "source": source,
                        "broker_orders_enabled": False,
                    }

            try:
                available_history = get_market_data(
                    symbol=symbol,
                    timeframe=timeframe,
                    limit=100,
                    closed_only=True,
                    source=source,
                )
                if len(available_history) < 100:
                    research_scan = {
                        "status": "awaiting_history",
                        "required_candles": 100,
                        "available_candles": len(available_history),
                    }
                else:
                    research_scan = scan_live_market(
                        symbol=symbol,
                        timeframe=timeframe,
                        limit=500,
                        source=source,
                    )
                    if research_scan.get("status") in {"completed", "completed_with_warnings"}:
                        research_scan["demo_dispatch"] = dispatch_research_setup_to_demo_if_enabled(
                            research_scan.get("setup"), source=source,
                        )
                    if research_scan.get("status") == "already_processed":
                        previous = research_scan.pop("original_result", None) or {}
                        research_scan = {
                            "status": "already_processed",
                            "deduplicated": True,
                            "scan_id": research_scan.get("scan_id"),
                            "candle_timestamp": research_scan.get("candle_timestamp"),
                            "previous_status": previous.get("status"),
                            "research_cycle_id": (previous.get("research") or {}).get("cycle_id"),
                            "setup_id": (previous.get("setup") or {}).get("id"),
                        }
            except Exception as scan_error:
                research_scan = {
                    "status": "error",
                    "error": str(scan_error)[:300],
                }

            results.append({
                "symbol": symbol,
                "timeframe": timeframe,
                "status": "warning" if quality["warnings"] else "healthy",
                "research_scan": research_scan,
                "demo_runtime": demo_runtime,
                "received": len(candles),
                "quality": quality,
                "import": imported,
            })
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            record_feed_result(
                provider="mt5_bridge",
                symbol=symbol,
                timeframe=timeframe,
                status="failed",
                message=str(error)[:500],
                details={"source": source},
            )
            results.append({
                "symbol": symbol,
                "timeframe": timeframe,
                "status": "rejected",
                "received": len(getattr(batch, "candles", [])),
                "error": str(error)[:300],
            })

    accepted = sum(item["status"] in {"healthy", "warning"} for item in results)
    return {
        "provider": "mt5_bridge",
        "source": source,
        "batch_count": len(results),
        "accepted_batches": accepted,
        "rejected_batches": len(results) - accepted,
        "results": results,
    }

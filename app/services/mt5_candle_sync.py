"""Validate and import closed MT5 candles into KITT's shared market dataset."""
from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta, timezone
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
from app.services.market_sessions import get_market_session_from_bridge, build_market_session_policy, record_market_session_state
from app.services.setup_engine import market_data_freshness
from app.live.bridge import get_bridge_status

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
    profile_id: str | None = None,
) -> dict[str, Any]:
    """Import closed candles only; invalid batches are isolated and never repaired."""
    source = f"mt5_ea:{broker.lower()}:{account_id}"
    results: list[dict[str, Any]] = []

    for batch in batches:
        timestamp_diagnostics: dict[str, Any] | None = None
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
            checked_at = datetime.now(timezone.utc)
            future_timestamps = [
                item for item in timestamps
                if item > checked_at + timedelta(seconds=60)
            ]
            timestamp_diagnostics = {
                "checked_at_utc": checked_at.isoformat(),
                "earliest_candle_utc": min(timestamps).isoformat(),
                "latest_candle_utc": max(timestamps).isoformat(),
                "future_tolerance_seconds": 60,
                "future_timestamp_count": len(future_timestamps),
                "maximum_future_seconds": round(
                    max((item - checked_at).total_seconds() for item in future_timestamps), 3
                ) if future_timestamps else 0,
            }
            if future_timestamps:
                raise ValueError(
                    "MT5 candle timestamps cannot be in the future "
                    f"(latest is {timestamp_diagnostics['maximum_future_seconds']} seconds ahead)."
                )

            quality = inspect_candles(candles, timeframe, check_staleness=False)
            if quality["status"] == "failed":
                raise ValueError("Candle integrity validation failed: " + "; ".join(quality["errors"][:5]))

            imported = import_market_csv(
                content=_csv_content(candles),
                symbol=symbol,
                timeframe=timeframe,
                source=source,
            )
            latest_timestamp = candles[-1]["timestamp"]
            # Feed integrity and market freshness are different dimensions.
            # Historical MT5 bars remain valid during a broker-confirmed closure;
            # freshness is still enforced independently before any live scan.
            candle_freshness = market_data_freshness(latest_timestamp, timeframe)
            feed_status = "warning" if quality["warnings"] else "healthy"
            record_feed_result(
                provider="mt5_ea",
                symbol=symbol,
                timeframe=timeframe,
                status=feed_status,
                received_count=len(candles),
                latest_timestamp=latest_timestamp,
                message="Closed MT5 candles synchronized into KITT market data.",
                details={
                    "source": source,
                    "quality": quality,
                    "freshness": candle_freshness,
                    "timestamp_diagnostics": timestamp_diagnostics,
                },
            )
            demo_runtime = {
                "source": source,
                "mode": "INTERNAL_DEMO_ONLY",
                "broker_orders_enabled": False,
            }
            if timeframe == "M1":
                try:
                    demo_runtime["monitor"] = monitor_current_demo_account_positions(source=source)
                    demo_runtime["learning"] = record_unobserved_demo_positions(limit=500)
                except Exception as demo_error:
                    demo_runtime["monitor_error"] = str(demo_error)[:300]

            try:
                # Run the session guard on every timeframe batch, using the
                # latest fresh M1 candle. This prevents a higher-timeframe scan
                # from dispatching after the Quick target/deadline was reached.
                demo_runtime["quick_sessions"] = process_active_quick_demo_sessions(source=source)
            except Exception as demo_error:
                demo_runtime["quick_session_error"] = str(demo_error)[:300]

            try:
                # Historical bars remain useful as strategy context, but a
                # stale broker batch must never trigger a "live" research scan.
                # This also keeps weekend/daily-break history from being
                # reprocessed as if a new market event had arrived.
                batch_freshness = candle_freshness
                if batch_freshness.get("status") != "fresh":
                    research_scan = {
                        "status": "held_stale_market_batch",
                        "candle_freshness": batch_freshness,
                        "live_scan_started": False,
                    }
                else:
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
                            bridge_snapshot = get_bridge_status(profile_id) if profile_id else {}
                            symbol_snapshot = next(
                                (item for item in bridge_snapshot.get("instruments", [])
                                 if item.get("symbol") == symbol),
                                {},
                            )
                            market_session = get_market_session_from_bridge(
                                symbol, bridge_snapshot,
                            )
                            record_market_session_state(market_session)
                            quotes_fresh = (
                                symbol_snapshot.get("quote_fresh") is True
                                and symbol_snapshot.get("quote_usable") is True
                            )
                            positions_reconciled = (
                                bridge_snapshot.get("connected") is True
                                and bridge_snapshot.get("authenticated") is True
                                and bridge_snapshot.get("account_snapshot_usable") is True
                                and bridge_snapshot.get("positions_truncated") is False
                            )
                            candle_freshness = market_data_freshness(latest_timestamp, timeframe)
                            session_policy = build_market_session_policy(
                                market_session,
                                quotes_fresh=quotes_fresh,
                                positions_reconciled=positions_reconciled,
                                candles_fresh=candle_freshness.get("status") == "fresh",
                            )
                            research_scan["market_session"] = market_session
                            research_scan["candle_freshness"] = candle_freshness
                            research_scan["session_policy"] = session_policy
                            # Internal virtual DEMO dispatch is separate from broker
                            # execution readiness; it still respects the authoritative
                            # market session and requires a fresh closed candle.
                            if market_session["state"] == "OPEN" and candle_freshness.get("status") == "fresh":
                                research_scan["demo_dispatch"] = dispatch_research_setup_to_demo_if_enabled(
                                    research_scan.get("setup"), source=source,
                                )
                            else:
                                research_scan["demo_dispatch"] = {
                                    "status": "held_session_or_candle_gate",
                                    "reason": market_session["reason"] if market_session["state"] != "OPEN" else candle_freshness.get("status", "CANDLE_NOT_FRESH"),
                                }
                            if (
                                profile_id
                                and session_policy["allow_new_positions"]
                                and candle_freshness.get("status") == "fresh"
                            ):
                                try:
                                    from app.live.signal_delivery import publish_research_scan_if_eligible
                                    from app.services.long_trading_ownership import read_long_trading_activation

                                    long_activation = read_long_trading_activation(profile_id)
                                    if long_activation.get("enabled") is True:
                                        research_scan["mql5_signal_delivery"] = publish_research_scan_if_eligible(
                                            profile_id, research_scan, owner_strategy="LONG",
                                        )
                                    else:
                                        # Research scans and setup lifecycle belong to Long Trading.
                                        # Quick opportunities are generated by its own market-data
                                        # pipeline; never relabel a research setup as a Quick signal.
                                        research_scan["mql5_signal_delivery"] = {
                                            "status": "held_long_activation_disabled",
                                            "reason": "Research-generated setups are Long-owned; Quick uses an independent opportunity pipeline.",
                                        }
                                except Exception as delivery_error:
                                    research_scan["mql5_signal_delivery"] = {
                                        "status": "not_published",
                                        "error": str(delivery_error)[:300],
                                    }
                            elif profile_id:
                                research_scan["mql5_signal_delivery"] = {
                                    "status": "held_session_or_recovery_gate",
                                    "reason": (
                                        market_session["reason"]
                                        if market_session["state"] != "OPEN"
                                        else candle_freshness.get("status", "CANDLE_NOT_FRESH")
                                    ),
                                    "new_positions_allowed": False,
                                    "existing_positions_policy": session_policy["existing_positions_policy"],
                                    "resume_blockers": session_policy["resume_blockers"],
                                }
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

            # Quick has its own M1 price-action pipeline. It is deliberately
            # outside the Research/Long scan and is invoked only on fresh
            # XAUUSD M1 candle batches.
            quick_opportunity: dict[str, Any] = {"status": "not_applicable"}
            if profile_id and symbol == "XAUUSD" and timeframe == "M1":
                try:
                    from app.services.quick_opportunity_pipeline import scan_and_publish_quick_opportunity
                    quick_opportunity = scan_and_publish_quick_opportunity(profile_id, symbol=symbol)
                except Exception as quick_error:
                    quick_opportunity = {
                        "status": "error",
                        "error": str(quick_error)[:300],
                    }

            results.append({
                "symbol": symbol,
                "timeframe": timeframe,
                "status": "warning" if quality["warnings"] else "healthy",
                "research_scan": research_scan,
                "quick_opportunity": quick_opportunity,
                "demo_runtime": demo_runtime,
                "received": len(candles),
                "quality": quality,
                "timestamp_diagnostics": timestamp_diagnostics,
                "import": imported,
            })
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            record_feed_result(
                provider="mt5_ea",
                symbol=symbol,
                timeframe=timeframe,
                status="failed",
                message=str(error)[:500],
                details={"source": source, "timestamp_diagnostics": timestamp_diagnostics},
            )
            results.append({
                "symbol": symbol,
                "timeframe": timeframe,
                "status": "rejected",
                "received": len(getattr(batch, "candles", [])),
                "error": str(error)[:300],
                "timestamp_diagnostics": timestamp_diagnostics,
            })

    accepted = sum(item["status"] in {"healthy", "warning"} for item in results)
    return {
        "provider": "mt5_ea",
        "source": source,
        "batch_count": len(results),
        "accepted_batches": accepted,
        "rejected_batches": len(results) - accepted,
        "results": results,
    }

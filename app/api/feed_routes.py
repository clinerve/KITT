
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.market_data.providers.registry import list_providers
from app.services.feed_monitor import (
    get_latest_feed_status,
    get_feed_summary,
)
from app.services.live_market_feed import ingest_market_data
from app.services.market_snapshot import build_market_snapshot
from app.services.live_market_monitor import scan_live_market
from app.services.scan_deduplication import list_research_scans
from app.services.market_sessions import (get_market_session_from_bridge, build_market_session_policy, record_market_session_state, get_market_session_state, get_market_recovery_evidence)
from app.services.market_data import get_market_data
from app.services.setup_engine import market_data_freshness
from app.live.bridge import get_bridge_status
from app.live.accounts import get_profile_broker


def _paired_mt5_source(profile_id: str = "default") -> str | None:
    binding = get_profile_broker(profile_id)
    broker = str(binding.get("broker") or "").strip().upper()
    account_id = str(binding.get("account_id") or "").strip()
    server_name = str(binding.get("server_name") or "").strip()
    bridge = get_bridge_status(profile_id)
    if not (
        broker in {"HEADWAY", "EXNESS"} and account_id and server_name
        and bridge.get("connected") is True and bridge.get("authenticated") is True
        and str(bridge.get("broker") or "").upper() == broker
        and str(bridge.get("account_id") or "") == account_id
        and str(bridge.get("server") or "").strip().casefold() == server_name.casefold()
    ):
        return None
    return f"mt5_ea:{broker.lower()}:{account_id}"


SUPPORTED_SYMBOLS = {"EURUSD", "XAUUSD"}
SUPPORTED_TIMEFRAMES = {"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"}

router = APIRouter(prefix="/feed-api", tags=["Market Data Feed"])


def _active_recovery_owner(
    long_activation: dict, recovery: dict, quick_ready: bool, long_ready: bool,
) -> tuple[str, bool]:
    """Require independent Quick and Long ledgers before market recovery.

    The active owner remains useful for dashboard context, but Quick and Long
    can both retain broker positions. One strategy passing reconciliation
    must never mask unresolved positions owned by the other strategy.
    """
    long_required = (
        long_activation.get("enabled") is True
        or long_activation.get("configured_enabled") is True
        or recovery.get("long_trading_required") is True
    )
    owner = "LONG" if long_required else "QUICK"
    return owner, bool(quick_ready and (long_ready if long_required else True))


class FeedIngestionRequest(BaseModel):
    symbol: str = Field(min_length=3, max_length=12)
    timeframe: str = Field(min_length=2, max_length=4)
    limit: int = Field(default=300, ge=30, le=2000)
    provider: str = "mt5_ea"
    source: str | None = Field(default=None, max_length=200)


@router.get("/providers")
def providers():
    return {"items": list_providers()}


@router.get("/status")
def feed_status(
    symbol: str | None = None,
    timeframe: str | None = None,
    source: str | None = Query(default=None, max_length=200),
):
    return {
        "summary": get_feed_summary(),
        "source_filter": source,
        "feeds": get_latest_feed_status(symbol, timeframe, source=source),
    }


@router.post("/ingest")
def ingest(request: FeedIngestionRequest):
    try:
        return ingest_market_data(
            symbol=request.symbol,
            timeframe=request.timeframe,
            limit=request.limit,
            provider_name=request.provider,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Market-data ingestion failed: {str(exc)[:300]}",
        )

@router.get("/snapshot/{symbol}/{timeframe}")
def market_snapshot(
    symbol: str,
    timeframe: str,
    limit: int = Query(default=300, ge=30, le=2000),
):
    try:
        paired_source = _paired_mt5_source()
        if not paired_source:
            raise HTTPException(status_code=409, detail="Authenticated paired MT5 market source is unavailable.")
        return build_market_snapshot(
            symbol=symbol, timeframe=timeframe, limit=limit,
            source=paired_source,
        )

    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Market snapshot failed: {str(exc)[:300]}")



@router.post("/scan")
def scan_market(request: FeedIngestionRequest):
    try:
        if request.symbol.strip().upper() not in SUPPORTED_SYMBOLS:
            raise ValueError("Unsupported instrument.")
        if request.timeframe.strip().upper() not in SUPPORTED_TIMEFRAMES:
            raise ValueError("Unsupported timeframe.")
        paired_source = _paired_mt5_source("default")
        if not paired_source:
            raise HTTPException(status_code=409, detail="Authenticated paired MT5 market source is unavailable.")
        if request.source and request.source != paired_source:
            raise ValueError("Requested research source is not the authenticated paired MT5 account.")
        return scan_live_market(
            symbol=request.symbol, timeframe=request.timeframe,
            limit=request.limit, source=paired_source,
        )
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Live market scan failed: {str(exc)[:300]}")



@router.get("/scan-history")
def scan_history(
    symbol: str | None = Query(default=None, min_length=3, max_length=12),
    timeframe: str | None = Query(default=None, min_length=2, max_length=4),
    source: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=50, ge=1, le=200),
):
    try:
        return {
            "items": list_research_scans(
                symbol=symbol,
                timeframe=timeframe,
                source=source,
                limit=limit,
            )
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/market-session/{symbol}")
def market_session(symbol: str, profile_id: str = "default"):
    try:
        profile_id = str(profile_id or "").strip()
        if not profile_id or len(profile_id) > 120:
            raise ValueError("A valid broker profile ID is required.")
        bridge = get_bridge_status(profile_id)
        session = get_market_session_from_bridge(symbol, bridge)
        record_market_session_state(session)
        instrument = next(
            (item for item in bridge.get("instruments", [])
             if item.get("symbol") == session["symbol"]),
            {},
        )
        latest_candles = get_market_data(
            symbol=session["symbol"], timeframe="M1", limit=1, closed_only=True,
            source=(
                f"mt5_ea:{str(bridge.get('broker') or '').lower()}:{bridge.get('account_id')}"
                if bridge.get("broker") and bridge.get("account_id") else None
            ),
        )
        candle_freshness = (
            market_data_freshness(latest_candles[-1].get("timestamp"), "M1")
            if latest_candles else {"status": "no_data"}
        )
        stored = get_market_recovery_evidence(profile_id, session["symbol"])
        recovery = stored["items"][0]["evidence"] if stored.get("items") else {}
        snapshot_complete = (
            bridge.get("connected") is True
            and bridge.get("authenticated") is True
            and bridge.get("account_snapshot_usable") is True
            and bridge.get("positions_truncated") is False
        )
        recovery_current = (
            bool(recovery)
            and bridge.get("connected") is True
            and bridge.get("authenticated") is True
            and recovery.get("bridge_last_seen_at") == bridge.get("last_seen_at")
            and recovery.get("broker") == bridge.get("broker")
            and str(recovery.get("account_id") or "") == str(bridge.get("account_id") or "")
            and recovery.get("account_trade_mode") == bridge.get("account_trade_mode")
            and str(recovery.get("server") or "").casefold() == str(bridge.get("server") or "").casefold()
        )
        command_clear = (
            recovery_current
            and recovery.get("execution_command_reconciliation", {}).get("unresolved_count") == 0
        )
        quick_reconciled = (
            recovery_current
            and recovery.get("quick_reconciliation_ready") is True
            and command_clear
        )
        long_reconciled = (
            recovery_current and recovery.get("long_reconciliation_ready") is True
        )
        from app.services.long_trading_ownership import read_long_trading_activation
        long_activation = read_long_trading_activation(profile_id)
        active_owner, owner_reconciled = _active_recovery_owner(
            long_activation, recovery, quick_reconciled, long_reconciled,
        )
        market_open = session.get("state") == "OPEN"
        session_snapshot = next(
            (item for item in bridge.get("market_sessions", [])
             if item.get("symbol") == session["symbol"]),
            {},
        )
        symbol_trade_mode = session_snapshot.get("symbol_trade_mode")
        if symbol_trade_mode is None:
            symbol_trade_mode = instrument.get("trade_mode")
        symbol_entry_allowed = (
            isinstance(symbol_trade_mode, int)
            and not isinstance(symbol_trade_mode, bool)
            and symbol_trade_mode in {1, 2, 4}
        )
        policy = build_market_session_policy(
            session,
            quotes_fresh=(
                instrument.get("quote_fresh") is True and instrument.get("quote_usable") is True
                if market_open else True
            ),
            positions_reconciled=snapshot_complete and owner_reconciled and command_clear,
            # A closed market is not expected to produce new ticks or candles.
            # Fresh M1 candles become mandatory again after MT5 reports OPEN.
            candles_fresh=(
                candle_freshness.get("status") == "fresh"
                and recovery_current
                and recovery.get("candles_fresh") is True
                if market_open else True
            ),
        )
        if not symbol_entry_allowed:
            policy["allow_new_positions"] = False
            policy["allow_live_scanning"] = False
            policy["resume_ready"] = False
            policy["resume_blockers"].append("BROKER_SYMBOL_NOT_ACCEPTING_NEW_ENTRIES")
        if bridge.get("account_trade_mode") != "DEMO":
            policy["allow_new_positions"] = False
            policy["allow_live_scanning"] = False
            policy["resume_ready"] = False
            policy["resume_blockers"].append("DEMO_ACCOUNT_REQUIRED_FOR_BROKER_ENTRY")
        policy["demo_account_ready"] = bridge.get("account_trade_mode") == "DEMO"
        policy["symbol_trade_mode"] = symbol_trade_mode
        policy["symbol_entry_allowed"] = symbol_entry_allowed
        policy["active_strategy_owner"] = active_owner
        policy["quick_reconciliation_ready"] = quick_reconciled
        policy["long_reconciliation_ready"] = long_reconciled
        policy["active_owner_reconciliation_ready"] = owner_reconciled
        policy["recovery_evidence_available"] = recovery_current
        policy.setdefault("resume_blockers", [])
        # Quick and Long have independent position ownership. Require both
        # ledgers when applicable; never let the preferred dashboard owner
        # hide unresolved exposure belonging to the other strategy.
        if not quick_reconciled:
            policy["resume_blockers"].append("QUICK_POSITION_RECONCILIATION_REQUIRED")
        if (
            long_activation.get("enabled") is True
            or long_activation.get("configured_enabled") is True
            or recovery.get("long_trading_required") is True
        ) and not long_reconciled:
            policy["resume_blockers"].append("LONG_POSITION_LEDGER_RECONCILIATION_REQUIRED")
        if not recovery_current:
            policy["resume_blockers"].append("CURRENT_SIGNED_HEARTBEAT_RECOVERY_EVIDENCE_REQUIRED")
        return {
            "session": session, "policy": policy,
            "candle_freshness": candle_freshness,
            "recovery_evidence": recovery,
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/market-session")
def market_session_states():
    return get_market_session_state()

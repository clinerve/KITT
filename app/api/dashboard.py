
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query

from app.db.database import (
    get_database_health,
    get_database_summary,
)
from app.services.health import get_system_health
from app.services.market_data import (
    get_market_data,
    get_market_data_summary,
)
from app.services.intelligence import run_market_analysis
from app.live.accounts import get_profile_broker
from app.live.bridge import get_bridge_status


router = APIRouter(
    prefix="/dashboard-api",
    tags=["Dashboard API"],
)

SUPPORTED_SYMBOLS = {"EURUSD", "XAUUSD"}

SUPPORTED_TIMEFRAMES = {
    "M1", "M5", "M15", "M30",
    "H1", "H4", "D1", "W1",
}

def _paired_mt5_source(profile_id: str = "default") -> str | None:
    """Return only the currently authenticated, identity-matched MT5 source."""
    binding = get_profile_broker(profile_id)
    broker = str(binding.get("broker") or "").strip().lower()
    account_id = str(binding.get("account_id") or "").strip()
    server_name = str(binding.get("server_name") or "").strip()
    if broker not in {"headway", "exness"} or not account_id or not server_name:
        return None
    bridge = get_bridge_status(profile_id)
    if not (
        bridge.get("connected") is True
        and bridge.get("authenticated") is True
        and str(bridge.get("broker") or "").strip().lower() == broker
        and str(bridge.get("account_id") or "").strip() == account_id
        and str(bridge.get("server") or "").strip().casefold() == server_name.casefold()
    ):
        return None
    return f"mt5_ea:{broker}:{account_id}"



def validate_market_request(symbol: str, timeframe: str):
    symbol = symbol.upper()
    timeframe = timeframe.upper()

    if symbol not in SUPPORTED_SYMBOLS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported symbol: {symbol}",
        )

    if timeframe not in SUPPORTED_TIMEFRAMES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported timeframe: {timeframe}",
        )

    return symbol, timeframe


@router.get("/overview")
def dashboard_overview():
    try:
        health = get_system_health()
        database = get_database_health()
        datasets = get_market_data_summary()
        database_summary = get_database_summary()
        bridge = get_bridge_status("default")
        paired_source = _paired_mt5_source("default")
        bridge_authenticated = paired_source is not None

        return {
            "status": "success",
            "timestamp": datetime.now(
                timezone.utc
            ).isoformat(),
            "system": health,
            "database": database,
            "market_data": datasets,
            "database_summary": database_summary,
            "environment": {
                "mode": "demo",
                "live_execution_enabled": False,
                "market_feed_connected": bridge_authenticated,
                "market_feed_provider": "mt5_ea" if bridge_authenticated else None,
                "market_feed_account": (
                    f"{bridge.get('broker')} · {bridge.get('server')}"
                    if bridge_authenticated else None
                ),
            },
        }

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Dashboard overview failed: {str(error)}",
        )


@router.get("/market/datasets")
def dashboard_market_datasets():
    try:
        return {
            "status": "success",
            **get_market_data_summary(),
        }

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Could not retrieve market datasets: {str(error)}",
        )


@router.get("/market/{symbol}/{timeframe}")
def dashboard_market_history(
    symbol: str,
    timeframe: str,
    limit: int = Query(default=500, ge=1, le=5000),
    source: str | None = Query(default=None),
):
    symbol, timeframe = validate_market_request(
        symbol,
        timeframe,
    )

    try:
        paired_source = _paired_mt5_source("default")
        if not paired_source:
            raise HTTPException(status_code=409, detail="Authenticated paired MT5 market source is unavailable.")
        if source and source != paired_source:
            raise HTTPException(status_code=409, detail="Requested market source is not the currently paired MT5 account.")
        candles = get_market_data(symbol, timeframe, limit, source=paired_source)
        return {
            "status": "success", "symbol": symbol, "timeframe": timeframe,
            "count": len(candles), "source_filter": paired_source,
            "candles": candles, "market_data_authority": "PAIRED_MT5_ONLY",
        }

    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Market history retrieval failed: {str(error)}",
        )


@router.get("/analysis/{symbol}/{timeframe}")
def dashboard_market_analysis(
    symbol: str,
    timeframe: str,
    limit: int = Query(default=500, ge=100, le=5000),
    source: str | None = Query(default=None),
):
    symbol, timeframe = validate_market_request(
        symbol,
        timeframe,
    )

    try:
        paired_source = _paired_mt5_source("default")
        if not paired_source:
            raise HTTPException(status_code=409, detail="Authenticated paired MT5 market source is unavailable.")
        if source and source != paired_source:
            raise HTTPException(status_code=409, detail="Requested analysis source is not the paired MT5 account.")
        result = run_market_analysis(
            symbol=symbol, timeframe=timeframe, limit=limit,
            source=paired_source,
            closed_only=True,
        )

        return {
            "status": "success",
            "symbol": symbol,
            "timeframe": timeframe,
            "analysis": result,
        }

    except HTTPException:
        raise
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Market analysis failed: {str(error)}",
        )


@router.get("/setups")
def dashboard_free_setups(
    symbol: str | None = None,
    timeframe: str | None = None,
    status: str | None = None,
    limit: int = Query(default=200, ge=1, le=500),
):
    """Serve persisted research setups instead of the retired empty placeholder."""
    from app.services.setup_engine import list_setups, setup_summary
    from app.services.setup_analytics import setup_analytics
    if symbol and symbol.strip().upper() not in SUPPORTED_SYMBOLS:
        raise HTTPException(status_code=400, detail="Unsupported instrument.")
    if timeframe and timeframe.strip().upper() not in SUPPORTED_TIMEFRAMES:
        raise HTTPException(status_code=400, detail="Unsupported timeframe.")
    items = list_setups(symbol=symbol, timeframe=timeframe, status=status, limit=limit)
    return {"status": "success", "count": len(items), "setups": items,
            "summary": setup_summary(),
            "analytics": setup_analytics(symbol=symbol, timeframe=timeframe)}


@router.get("/system/health")
def dashboard_system_health():
    try:
        return {
            "status": "success",
            "system": get_system_health(),
            "database": get_database_health(),
            "timestamp": datetime.now(
                timezone.utc
            ).isoformat(),
        }

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"System health check failed: {str(error)}",
        )

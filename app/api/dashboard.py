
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


router = APIRouter(
    prefix="/dashboard-api",
    tags=["Dashboard API"],
)

SUPPORTED_SYMBOLS = {"EURUSD", "XAUUSD"}

SUPPORTED_TIMEFRAMES = {
    "M1", "M5", "M15", "M30",
    "H1", "H4", "D1", "W1",
}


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
                "market_feed_connected": False,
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
        candles = get_market_data(
            symbol,
            timeframe,
            limit,
        )

        if source:
            candles = [
                candle
                for candle in candles
                if candle.get("source") == source
            ]

        return {
            "status": "success",
            "symbol": symbol,
            "timeframe": timeframe,
            "count": len(candles),
            "source_filter": source,
            "candles": candles,
        }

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
        result = run_market_analysis(
            symbol=symbol,
            timeframe=timeframe,
            limit=limit,
            source=source,
        )

        return {
            "status": "success",
            "symbol": symbol,
            "timeframe": timeframe,
            "analysis": result,
        }

    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error),
        )

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Market analysis failed: {str(error)}",
        )


@router.get("/setups")
def dashboard_free_setups():
    return {
        "status": "not_available",
        "count": 0,
        "setups": [],
        "message": (
            "The dedicated setup lifecycle and persistence "
            "service has not been implemented yet."
        ),
    }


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


from fastapi import APIRouter

from app.core.config import settings
from app.services.health import get_system_health

from app.db.database import (
    get_database_health,
    get_database_summary
)

from fastapi import UploadFile, File, HTTPException, Query

from app.services.market_data import (
    import_market_csv,
    get_market_data,
    get_market_data_summary
)

from fastapi import HTTPException

from app.services.intelligence import (
    run_market_analysis
)

from app.services.strategy import get_strategy_analysis
router = APIRouter()


@router.get("/")
def home():
    return {
        "name": settings.APP_NAME,
        "version": settings.VERSION,
        "status": "operational",
        "trading_mode": settings.TRADING_MODE
    }


@router.get("/health")
def health():
    return get_system_health()


@router.get("/system/info")
def system_info():
    return {
        "application": settings.APP_NAME,
        "version": settings.VERSION,
        "environment": settings.ENVIRONMENT,
        "trading_mode": settings.TRADING_MODE,
        "execution_enabled": False
    }


@router.get("/database/health")
def database_health():
    return get_database_health()


@router.get("/database/summary")
def database_summary():
    return get_database_summary()


@router.post("/market-data/import")
async def import_market_data(
    symbol: str = Query(...),
    timeframe: str = Query(...),
    source: str = Query(...),
    file: UploadFile = File(...)
):
    if file.filename is None or not file.filename.lower().endswith(".csv"):
        raise HTTPException(
            status_code=400,
            detail="Only CSV files are accepted"
        )

    if symbol not in {"EURUSD", "XAUUSD"}:
        raise HTTPException(
            status_code=400,
            detail="Unsupported instrument"
        )

    allowed_timeframes = {
        "M1", "M5", "M15", "M30",
        "H1", "H4", "D1", "W1"
    }

    if timeframe not in allowed_timeframes:
        raise HTTPException(
            status_code=400,
            detail="Unsupported timeframe"
        )

    if not source.strip() or len(source) > 100:
        raise HTTPException(
            status_code=400,
            detail="Invalid data source"
        )

    content = await file.read(10 * 1024 * 1024 + 1)

    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(
            status_code=413,
            detail="CSV file exceeds 10 MB limit"
        )

    try:
        return import_market_csv(
            content=content,
            symbol=symbol,
            timeframe=timeframe,
            source=source
        )

    except (ValueError, UnicodeDecodeError) as error:
        raise HTTPException(
            status_code=400,
            detail=str(error)
        )


@router.get("/market-data/summary")
def market_data_summary():
    return get_market_data_summary()


@router.get("/market-data/{symbol}/{timeframe}")
def market_data_history(
    symbol: str,
    timeframe: str,
    limit: int = 500
):
    if symbol not in {"EURUSD", "XAUUSD"}:
        raise HTTPException(
            status_code=400,
            detail="Unsupported instrument"
        )

    if limit < 1 or limit > 5000:
        raise HTTPException(
            status_code=400,
            detail="Limit must be between 1 and 5000"
        )

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "candles": get_market_data(
            symbol,
            timeframe,
            limit
        )
    }

@router.get("/intelligence/{symbol}/{timeframe}")
def market_intelligence(
    symbol: str,
    timeframe: str,
    limit: int = 500,
    source: str | None = None
):
    if symbol not in {"EURUSD", "XAUUSD"}:
        raise HTTPException(
            status_code=400,
            detail="Unsupported instrument"
        )

    allowed_timeframes = {
        "M1", "M5", "M15", "M30",
        "H1", "H4", "D1", "W1"
    }

    if timeframe not in allowed_timeframes:
        raise HTTPException(
            status_code=400,
            detail="Unsupported timeframe"
        )

    if limit < 100 or limit > 5000:
        raise HTTPException(
            status_code=400,
            detail="Limit must be between 100 and 5000"
        )

    try:
        return run_market_analysis(
            symbol=symbol,
            timeframe=timeframe,
            limit=limit,
            source=source
        )

    except ValueError as error:
        raise HTTPException(
            status_code=409,
            detail=str(error)
        )

@router.get("/intelligence/{symbol}")
def multi_timeframe_intelligence(
    symbol: str,
    timeframes: str = "M15,H1,H4",
    source: str | None = None
):
    if symbol not in {"EURUSD", "XAUUSD"}:
        raise HTTPException(
            status_code=400,
            detail="Unsupported instrument"
        )

    allowed = {
        "M1", "M5", "M15", "M30",
        "H1", "H4", "D1", "W1"
    }

    requested = [
        item.strip().upper()
        for item in timeframes.split(",")
        if item.strip()
    ]

    if not requested or len(requested) > 5:
        raise HTTPException(
            status_code=400,
            detail="Request between 1 and 5 timeframes"
        )

    if len(set(requested)) != len(requested):
        raise HTTPException(
            status_code=400,
            detail="Duplicate timeframes are not allowed"
        )

    if not set(requested).issubset(allowed):
        raise HTTPException(
            status_code=400,
            detail="One or more timeframes are unsupported"
        )

    results = {}

    for timeframe in requested:
        try:
            results[timeframe] = run_market_analysis(
                symbol=symbol,
                timeframe=timeframe,
                limit=500,
                source=source
            )

        except ValueError as error:
            raise HTTPException(
                status_code=409,
                detail=str(error)
            )

    return {
        "symbol": symbol,
        "source": source,
        "analysis": results
    }


from fastapi import APIRouter, HTTPException, Query

from app.services.setup_engine import (
    generate_setup,
    get_setup,
    list_setups,
    setup_summary,
)
from app.services.setup_analytics import setup_analytics

router = APIRouter(
    prefix="/setup-api",
    tags=["Research Setups"],
)


@router.post("/generate/{symbol}/{timeframe}")
def api_generate_setup(
    symbol: str,
    timeframe: str,
    limit: int = Query(default=500, ge=100, le=5000),
):
    try:
        result = generate_setup(
            symbol,
            timeframe,
            limit,
        )

        return {
            "status": "success",
            "setup": result,
        }

    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error),
        )

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Setup generation failed: {str(error)}",
        )


@router.get("/summary")
def api_setup_summary():
    try:
        return {
            "status": "success",
            "summary": setup_summary(),
        }

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Setup summary failed: {str(error)}",
        )


@router.get("/")
def api_list_setups(
    symbol: str | None = None,
    timeframe: str | None = None,
    status: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
):
    try:
        results = list_setups(
            symbol=symbol,
            timeframe=timeframe,
            status=status,
            limit=limit,
        )

        return {
            "status": "success",
            "count": len(results),
            "setups": results,
        }

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Could not retrieve setups: {str(error)}",
        )

@router.get("/analytics/summary")
def api_setup_analytics(
    symbol: str | None = None,
    timeframe: str | None = None,
    strategy_version: str | None = None,
):
    try:
        return {
            "status": "success",
            "analytics": setup_analytics(
                symbol=symbol,
                timeframe=timeframe,
                strategy_version=strategy_version,
            ),
        }

    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error),
        )

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail="Setup analytics could not be calculated.",
        )

@router.get("/{setup_id}")
def api_get_setup(setup_id: str):
    try:
        result = get_setup(setup_id)

        if result is None:
            raise HTTPException(
                status_code=404,
                detail="Setup not found.",
            )

        return {
            "status": "success",
            "setup": result,
        }

    except HTTPException:
        raise

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Could not retrieve setup: {str(error)}",
        )

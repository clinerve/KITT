
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.services.market_data import get_market_data, get_market_data_coverage
from app.services.data_quality import inspect_candles
from app.services.multi_timeframe import get_multi_timeframe_analysis
from app.intelligence.confidence import calculate_evidence_score
from app.services.strategy_registry import (
    register_strategy,
    get_strategy,
    list_strategies,
    update_strategy_status,
)
from app.services.setup_lifecycle import (
    create_setup,
    get_setup,
    list_setups,
    transition_setup,
    setup_events,
)
from app.services.research_pipeline import run_research_cycle
from app.services.research_history import list_research_cycles, get_research_cycle
from app.live.accounts import get_profile_broker
from app.live.bridge import get_bridge_status

router = APIRouter(prefix="/research-api", tags=["Research Intelligence"])


def _paired_mt5_source() -> str | None:
    binding = get_profile_broker("default")
    broker = str(binding.get("broker") or "").strip().lower()
    account_id = str(binding.get("account_id") or "").strip()
    server_name = str(binding.get("server_name") or "").strip()
    bridge = get_bridge_status("default")
    if not (
        broker in {"headway", "exness"} and account_id and server_name
        and bridge.get("connected") is True and bridge.get("authenticated") is True
        and str(bridge.get("broker") or "").lower() == broker
        and str(bridge.get("account_id") or "") == account_id
        and str(bridge.get("server") or "").strip().casefold() == server_name.casefold()
    ):
        raise HTTPException(status_code=409, detail="Authenticated paired MT5 market source is unavailable.")
    return f"mt5_ea:{broker}:{account_id}"


class StrategyRegistration(BaseModel):
    strategy_name: str = Field(min_length=1, max_length=100)
    version: str = Field(min_length=1, max_length=40)
    definition: dict[str, Any]


class StrategyStatusUpdate(BaseModel):
    status: str
    validation: dict[str, Any] | None = None


class SetupCreateRequest(BaseModel):
    setup_id: str = Field(min_length=1, max_length=100)
    symbol: str
    timeframe: str
    direction: str
    setup_data: dict[str, Any]


class SetupTransitionRequest(BaseModel):
    status: str
    reason: str = Field(min_length=1, max_length=500)


class EvidenceScoreRequest(BaseModel):
    trend: str = "unknown"
    structure: str = "unknown"
    momentum: str = "unknown"
    volatility: str = "unknown"
    timeframe_agreement: str = "unknown"
    data_quality: str = "unknown"

@router.post("/cycle/{symbol}/{timeframe}")
def research_cycle(
    symbol: str,
    timeframe: str,
    limit: int = Query(default=300, ge=30, le=2000),
    timeframes: str = Query(default="H1,H4,D1"),
):
    try:
        selected_timeframes = [
            value.strip().upper()
            for value in timeframes.split(",")
            if value.strip()
        ]

        if not selected_timeframes:
            raise ValueError(
                "At least one analysis timeframe is required."
            )

        return run_research_cycle(
            symbol=symbol, timeframe=timeframe, limit=limit,
            timeframes=selected_timeframes, source=_paired_mt5_source(),
            closed_only=True,
        )

    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc),
        )
    except Exception:
        raise HTTPException(
            status_code=500,
            detail="The research cycle could not be completed.",
        )
    
@router.get("/cycles")
def research_cycle_history(
    symbol: str | None = None,
    timeframe: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
):
    if symbol and symbol.strip().upper() not in {"EURUSD", "XAUUSD"}:
        raise HTTPException(status_code=400, detail="Unsupported research instrument.")
    allowed = {"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"}
    if timeframe and timeframe.strip().upper() not in allowed:
        raise HTTPException(status_code=400, detail="Unsupported research timeframe.")
    items = list_research_cycles(symbol, timeframe, limit)
    return {"items": items, "count": len(items)}


@router.get("/cycles/{cycle_id}")
def research_cycle_detail(cycle_id: str):
    result = get_research_cycle(cycle_id)
    if not result:
        raise HTTPException(status_code=404, detail="Research cycle not found.")
    return result


@router.get("/multi-timeframe/{symbol}")
def multi_timeframe(
    symbol: str,
    timeframes: str = Query(default="H1,H4,D1"),
    limit: int = Query(default=300, ge=30, le=2000),
):
    try:
        selected = tuple(
            value.strip().upper()
            for value in timeframes.split(",")
            if value.strip()
        )
        return get_multi_timeframe_analysis(
            symbol, selected, limit, source=_paired_mt5_source(),
            closed_only=True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/coverage/{timeframe}")
def market_data_coverage(
    timeframe: str,
    limit_per_source: int = Query(default=20000, ge=100, le=20000),
):
    try:
        return get_market_data_coverage(timeframe, limit_per_source)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/data-quality/{symbol}/{timeframe}")
def data_quality(symbol: str, timeframe: str, limit: int = 500):
    try:
        candles = get_market_data(
            symbol=symbol.upper(), timeframe=timeframe.upper(),
            limit=max(1, min(limit, 2000)), source=_paired_mt5_source(),
            closed_only=True,
        )
        return {
            "symbol": symbol.upper(),
            **inspect_candles(candles, timeframe),
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/evidence-score")
def evidence_score(request: EvidenceScoreRequest):
    return calculate_evidence_score(**request.model_dump())


@router.post("/strategies")
def create_strategy(request: StrategyRegistration):
    try:
        return register_strategy(
            request.strategy_name,
            request.version,
            request.definition,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.get("/strategies")
def strategies(strategy_name: str | None = None):
    return {"items": list_strategies(strategy_name)}


@router.get("/strategies/{strategy_name}/{version}")
def strategy_detail(strategy_name: str, version: str):
    result = get_strategy(strategy_name, version)
    if not result:
        raise HTTPException(status_code=404, detail="Strategy version not found.")
    return result


@router.patch("/strategies/{strategy_name}/{version}/status")
def strategy_status(
    strategy_name: str,
    version: str,
    request: StrategyStatusUpdate,
):
    try:
        return update_strategy_status(
            strategy_name,
            version,
            request.status,
            request.validation,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/setups")
def create_research_setup(request: SetupCreateRequest):
    try:
        return create_setup(
            request.setup_id,
            request.symbol,
            request.timeframe,
            request.direction,
            request.setup_data,
        )
    except (ValueError, Exception) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/setups")
def research_setups(
    status: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
):
    return {"items": list_setups(status, limit)}


@router.get("/setups/{setup_id}")
def research_setup_detail(setup_id: str):
    result = get_setup(setup_id)
    if not result:
        raise HTTPException(status_code=404, detail="Setup not found.")
    return result


@router.patch("/setups/{setup_id}/status")
def research_setup_status(
    setup_id: str,
    request: SetupTransitionRequest,
):
    try:
        return transition_setup(setup_id, request.status, request.reason)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/setups/{setup_id}/events")
def research_setup_history(setup_id: str):
    if not get_setup(setup_id):
        raise HTTPException(status_code=404, detail="Setup not found.")
    return {"items": setup_events(setup_id)}

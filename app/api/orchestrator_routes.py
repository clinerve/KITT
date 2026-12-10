
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.services.research_audit import list_research_audit_events, verify_research_audit_chain

from app.services.orchestrator import (
    run_research_cycle,
    get_research_run,
    list_research_runs,
)


router = APIRouter(
    prefix="/orchestrator-api",
    tags=["KITT Orchestration"],
)


class ResearchCycleRequest(BaseModel):
    symbol: str = Field(min_length=3, max_length=12)
    timeframe: str = "H1"
    limit: int = Field(default=300, ge=30, le=2000)
    source: str | None = None


@router.post("/run")
def start_research_cycle(request: ResearchCycleRequest):
    try:
        return run_research_cycle(
            symbol=request.symbol,
            timeframe=request.timeframe,
            limit=request.limit,
            source=request.source,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/runs")
def research_runs(
    symbol: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
):
    return {
        "items": list_research_runs(
            symbol=symbol,
            limit=limit,
        )
    }


@router.get("/runs/{run_id}")
def research_run_detail(run_id: str):
    result = get_research_run(run_id)

    if not result:
        raise HTTPException(
            status_code=404,
            detail="Research run not found.",
        )

    return result


@router.get("/runs/{run_id}/audit")
def research_run_audit(run_id: str):
    if not get_research_run(run_id):
        raise HTTPException(status_code=404, detail="Research run not found.")
    try:
        return {
            **list_research_audit_events("research_run", run_id),
            "chain": verify_research_audit_chain(),
        }
    except Exception:
        raise HTTPException(status_code=409, detail="Research audit integrity verification failed.")

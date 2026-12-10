
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.research_schedule_worker import research_schedule_worker
from app.services.research_scheduler import (
    configure_schedule,
    get_schedules,
    run_scheduled_research,
)


router = APIRouter(
    prefix="/scheduler-api",
    tags=["Research Scheduler"],
)


class ScheduleRequest(BaseModel):
    symbol: str
    timeframe: str
    enabled: bool = False
    interval_minutes: int = Field(default=60, ge=5, le=1440)


class ScheduleRunRequest(BaseModel):
    symbol: str
    timeframe: str
    limit: int = Field(default=300, ge=30, le=2000)


@router.get("/schedules")
def schedules():
    return {"items": get_schedules()}


@router.put("/schedules")
def update_schedule(request: ScheduleRequest):
    try:
        return {
            "items": configure_schedule(
                request.symbol,
                request.timeframe,
                request.enabled,
                request.interval_minutes,
            )
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/run")
def run_schedule(request: ScheduleRunRequest):
    try:
        return run_scheduled_research(
            request.symbol,
            request.timeframe,
            request.limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))



@router.get("/worker")
def schedule_worker_status():
    return research_schedule_worker.status()

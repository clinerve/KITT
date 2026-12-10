from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.auto_bot import (
    get_auto_bot_config,
    update_auto_bot_config,
    get_active_session,
    start_session,
    stop_session,
    run_auto_bot_cycle,
    list_auto_bot_cycles,
)

router = APIRouter(prefix="/auto-bot-api", tags=["KITT Auto Bot"])


class AutoBotConfigRequest(BaseModel):
    enabled: bool | None = None
    section: str | None = None
    symbols: list[str] | None = None
    quick_timeframe: str | None = None
    position_timeframe: str | None = None
    portfolio_enabled: bool | None = None
    cycle_interval_seconds: int | None = Field(default=None, ge=15, le=3600)
    session_profit_target: float | None = Field(default=None, ge=0)
    session_loss_limit: float | None = Field(default=None, ge=0)
    max_open_positions: int | None = Field(default=None, ge=1, le=10)
    mode: str | None = None


class SessionRequest(BaseModel):
    section: str | None = None


class StopSessionRequest(BaseModel):
    reason: str = "Operator stopped session"


@router.get("/config")
def read_config():
    return {"status": "success", "config": get_auto_bot_config()}


@router.put("/config")
def write_config(payload: AutoBotConfigRequest):
    try:
        return {
            "status": "success",
            "config": update_auto_bot_config(payload.model_dump(exclude_unset=True)),
        }
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/status")
def read_status():
    config = get_auto_bot_config()
    return {
        "status": "success",
        "config": config,
        "active_session": get_active_session(),
        "recent_cycles": list_auto_bot_cycles(10),
        "execution_policy": "MONITOR_ONLY",
        "live_broker_execution": False,
    }


@router.post("/sessions/start")
def create_session(payload: SessionRequest):
    try:
        return {"status": "success", "session": start_session(payload.section)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/sessions/stop")
def end_session(payload: StopSessionRequest):
    return {"status": "success", "session": stop_session(payload.reason)}


@router.post("/cycles/run")
def run_cycle():
    return {"status": "success", "cycle": run_auto_bot_cycle()}


@router.get("/cycles")
def read_cycles(limit: int = 25):
    return {"status": "success", "cycles": list_auto_bot_cycles(limit)}

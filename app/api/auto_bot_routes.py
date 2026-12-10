from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, ConfigDict
from typing import Literal

from app.services.auto_bot import (
    get_active_auto_bot_session,
    get_auto_bot_session,
    initialise_auto_bot_schema,
    request_auto_bot_stop,
    start_auto_bot_session,
)

router = APIRouter(prefix="/auto-bot-api", tags=["KITT Auto Bot"])


class AutoBotStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: str = Field(min_length=1, max_length=120)
    environment: Literal["DEMO", "LIVE"] = "DEMO"
    mode: Literal["QUICK", "POSITION"]
    symbol: Literal["EURUSD", "XAUUSD"]
    timeframe: Literal["M1", "M5", "M15", "M30", "H1", "H4", "D1"]
    target_profit: float | None = Field(default=None, gt=0)
    max_open_positions: int = Field(default=1, ge=1, le=5)
    max_session_loss: float | None = Field(default=None, gt=0)


class AutoBotStopRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(default="USER_REQUESTED_STOP", min_length=1, max_length=120)


@router.on_event("startup")
def initialise_auto_bot():
    initialise_auto_bot_schema()


@router.get("/accounts/{account_id}/session")
def active_session(account_id: str):
    return {
        "status": "success",
        "session": get_active_auto_bot_session(account_id),
        "broker_orders_enabled": False,
    }


@router.get("/sessions/{session_id}")
def read_session(session_id: str):
    session = get_auto_bot_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Auto Bot session not found.")
    return {"status": "success", "session": session, "broker_orders_enabled": False}


@router.post("/activate")
def activate_auto_bot(payload: AutoBotStartRequest):
    try:
        session = start_auto_bot_session(**payload.model_dump())
        return {
            "status": "activated",
            "session": session,
            "execution_mode": "INTERNAL_DEMO_ONLY",
            "broker_orders_enabled": False,
            "message": (
                "Auto Bot session activated. DEMO entry dispatch is governed by "
                "the session controller and existing autonomous DEMO permission."
            ),
        }
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error))


@router.post("/sessions/{session_id}/stop")
def stop_auto_bot(session_id: str, payload: AutoBotStopRequest):
    try:
        session = request_auto_bot_stop(session_id, payload.reason)
        return {
            "status": "stopping",
            "session": session,
            "message": "New entries are disabled; existing DEMO positions remain under management.",
            "broker_orders_enabled": False,
        }
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error))

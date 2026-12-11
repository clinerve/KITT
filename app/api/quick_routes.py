from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.demo_account import get_account
from app.services.quick_trading import (
    get_active_quick_session,
    get_quick_session,
    start_quick_session,
)

router = APIRouter(prefix="/quick-api", tags=["Quick Trading"])


class QuickSessionStartRequest(BaseModel):
    profit_target: float = Field(ge=10, le=500000, allow_inf_nan=False)


@router.post("/accounts/{account_id}/sessions")
def create_quick_session(account_id: str, payload: QuickSessionStartRequest):
    account = get_account(account_id)
    if not account or not account.get("enabled"):
        raise HTTPException(status_code=404, detail="An active KITT demo account is required.")
    if str(account.get("currency", "")).upper() != "USD":
        raise HTTPException(
            status_code=409,
            detail="Quick Trading currently requires a USD-denominated demo account.",
        )
    try:
        session = start_quick_session(account_id, payload.profit_target)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        "status": "success",
        "session": session,
        "execution_enabled": False,
        "message": "Quick Trading session created in monitoring-only mode; broker order submission is disabled.",
    }


@router.get("/accounts/{account_id}/sessions/active")
def read_active_quick_session(account_id: str):
    account = get_account(account_id)
    if not account:
        raise HTTPException(status_code=404, detail="KITT demo account was not found.")
    return {
        "status": "success",
        "session": get_active_quick_session(account_id),
        "execution_enabled": False,
    }


@router.get("/sessions/{session_id}")
def read_quick_session(session_id: str):
    session = get_quick_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Quick Trading session was not found.")
    return {
        "status": "success",
        "session": session,
        "execution_enabled": False,
    }

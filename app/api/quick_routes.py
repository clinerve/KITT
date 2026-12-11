from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from typing import Literal

from app.services.demo_account import get_account
from app.live.bridge import get_bridge_status
from app.services.quick_session_ownership import (
    bind_quick_session_ownership,
    get_quick_session_ownership,
    identify_session_positions,
    reconcile_quick_session_pnl,
    confirm_quick_session_closure,
    calculate_quick_session_sizing_preflight,
    process_quick_broker_session,
)
from app.services.quick_trading import (
    get_active_quick_session,
    get_latest_quick_session,
    get_quick_session,
    start_quick_session,
)

router = APIRouter(prefix="/quick-api", tags=["Quick Trading"])


class QuickSessionStartRequest(BaseModel):
    profit_target: float = Field(ge=10, le=500000, allow_inf_nan=False)
    execution_mode: Literal["VIRTUAL_DEMO", "BROKER_MONITOR_ONLY"] = "VIRTUAL_DEMO"


class QuickSessionOwnershipRequest(BaseModel):
    profile_id: str = Field(min_length=1, max_length=80)


class QuickSessionSizingPreflightRequest(BaseModel):
    symbol: str = Field(pattern="^(EURUSD|XAUUSD)$")
    direction: str = Field(pattern="^(BUY|SELL)$")
    stop_loss: float = Field(gt=0, allow_inf_nan=False)
    risk_budget_percent: float = Field(gt=0, le=2, allow_inf_nan=False)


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
        session = start_quick_session(
            account_id, payload.profit_target,
            execution_mode=payload.execution_mode,
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        "status": "success",
        "session": session,
        "execution_enabled": False,
        "order_submission_enabled": False,
        "position_closure_enabled": False,
        "message": (
            "Virtual Demo Quick Trading session created; broker orders are disabled."
            if session.get("execution_mode") == "VIRTUAL_DEMO"
            else "Broker-monitor session created; it can reconcile telemetry but cannot submit or close broker orders."
        ),
    }


@router.get("/accounts/{account_id}/sessions/latest")
def read_latest_quick_session(account_id: str):
    account = get_account(account_id)
    if not account:
        raise HTTPException(status_code=404, detail="KITT demo account was not found.")
    return {
        "status": "success",
        "session": get_latest_quick_session(account_id),
        "execution_enabled": False,
        "order_submission_enabled": False,
        "position_closure_enabled": False,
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



@router.post("/sessions/{session_id}/ownership")
def bind_quick_session_broker_ownership(
    session_id: str,
    payload: QuickSessionOwnershipRequest,
):
    try:
        ownership = bind_quick_session_ownership(session_id, payload.profile_id)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        "status": "success",
        "ownership": ownership,
        "execution_enabled": False,
        "order_submission_enabled": False,
        "position_closure_enabled": False,
    }


@router.get("/sessions/{session_id}/ownership")
def read_quick_session_broker_ownership(session_id: str):
    session = get_quick_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Quick Trading session was not found.")
    ownership = get_quick_session_ownership(session_id)
    if ownership is None:
        raise HTTPException(
            status_code=409,
            detail="Quick Trading session has not been bound to a broker account.",
        )
    try:
        reconciliation = identify_session_positions(
            session_id,
            get_bridge_status(ownership["profile_id"]),
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        "status": "success",
        "ownership": ownership,
        "reconciliation": reconciliation,
        "execution_enabled": False,
        "order_submission_enabled": False,
        "position_closure_enabled": False,
    }



@router.post("/sessions/{session_id}/reconcile")
def reconcile_quick_session_broker_pnl(session_id: str):
    try:
        result = reconcile_quick_session_pnl(session_id)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        "status": "success",
        "reconciliation": result,
        "execution_enabled": False,
        "order_submission_enabled": False,
        "position_closure_enabled": False,
    }


@router.post("/sessions/{session_id}/confirm-closure")
def confirm_quick_session_broker_closure(session_id: str):
    try:
        result = confirm_quick_session_closure(session_id)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        "status": "success",
        "closure": result,
        "execution_enabled": False,
        "order_submission_enabled": False,
        "position_closure_enabled": False,
    }



@router.post("/sessions/{session_id}/sizing-preflight")
def preflight_quick_session_sizing(
    session_id: str,
    payload: QuickSessionSizingPreflightRequest,
):
    try:
        result = calculate_quick_session_sizing_preflight(
            session_id,
            symbol=payload.symbol,
            direction=payload.direction,
            stop_loss=payload.stop_loss,
            risk_budget_percent=payload.risk_budget_percent,
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        "status": "preflight_passed" if result["sizing"]["sizing"]["approved"] else "preflight_rejected",
        "preflight": result,
        "execution_enabled": False,
        "order_submission_enabled": False,
        "position_closure_enabled": False,
    }


@router.post("/sessions/{session_id}/process")
def process_broker_quick_session(session_id: str):
    """Reconcile target/deadline P/L and queue closures for this session's Demo positions."""
    try:
        result = process_quick_broker_session(session_id)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        "status": "success",
        **result,
        "demo_only": True,
        "live_order_submission_enabled": False,
    }

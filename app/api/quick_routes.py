from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from typing import Literal

from app.services.demo_account import get_account
from app.live.bridge import get_bridge_status
from app.live.accounts import get_profile_broker
from app.live.execution_commands import _execution_terminal, read_live_quick_execution_permission
from app.live.accounts import get_profile_broker
from app.live.execution_commands import queue_quick_session_entry, read_live_quick_execution_permission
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
    start_quick_session, fail_quick_session,
)

router = APIRouter(prefix="/quick-api", tags=["Quick Trading"])


class QuickSessionStartRequest(BaseModel):
    profit_target: float = Field(ge=10, le=500000, allow_inf_nan=False)
    execution_mode: Literal["VIRTUAL_DEMO", "BROKER_MONITOR_ONLY"] = "VIRTUAL_DEMO"
    profile_id: str | None = Field(default=None, min_length=1, max_length=80)


class QuickBrokerSessionStartRequest(BaseModel):
    profit_target: float = Field(ge=10, le=500000, allow_inf_nan=False)


class QuickSessionOwnershipRequest(BaseModel):
    profile_id: str = Field(min_length=1, max_length=80)


class QuickSessionEntryRequest(BaseModel):
    profile_id: str = Field(min_length=1, max_length=80)
    signal_id: str = Field(min_length=1, max_length=64)


class QuickSessionSizingPreflightRequest(BaseModel):
    symbol: str = Field(pattern="^(EURUSD|XAUUSD)$")
    direction: str = Field(pattern="^(BUY|SELL)$")
    stop_loss: float = Field(gt=0, allow_inf_nan=False)
    risk_budget_percent: float = Field(gt=0, le=2, allow_inf_nan=False)


@router.post("/accounts/{account_id}/sessions")
def create_quick_session(account_id: str, payload: QuickSessionStartRequest):
    profile_id = payload.profile_id
    broker_binding = None
    if payload.execution_mode == "BROKER_MONITOR_ONLY":
        if not profile_id:
            raise HTTPException(status_code=422, detail="profile_id is required for broker-account Quick Trading.")
        broker_binding = get_profile_broker(profile_id)
        if (
            not broker_binding.get("broker") or not broker_binding.get("account_id")
            or str(broker_binding.get("account_id")) != str(account_id)
        ):
            raise HTTPException(status_code=409, detail="The URL account ID must match the broker account bound to this profile.")
        bridge = get_bridge_status(profile_id)
        if (
            bridge.get("connected") is not True or bridge.get("authenticated") is not True
            or bridge.get("trading_allowed") is not True
            or str(bridge.get("account_currency") or "").upper() != "USD"
        ):
            raise HTTPException(status_code=409, detail="A fresh authenticated, trading-enabled USD MT5 account is required.")
        if bridge.get("account_trade_mode") == "REAL" and not read_live_quick_execution_permission(profile_id).get("armed"):
            raise HTTPException(status_code=409, detail="Live Quick Trading must be explicitly armed for this real account first.")
        if bridge.get("account_trade_mode") not in {"DEMO", "REAL"}:
            raise HTTPException(status_code=409, detail="Quick Trading supports only MT5 Demo or Real accounts.")
        session_account_key = f"broker:{profile_id}:{account_id}"
    else:
        account = get_account(account_id)
        if not account or not account.get("enabled"):
            raise HTTPException(status_code=404, detail="An active KITT demo account is required.")
        if str(account.get("currency", "")).upper() != "USD":
            raise HTTPException(status_code=409, detail="Quick Trading currently requires a USD-denominated demo account.")
        session_account_key = account_id
    try:
        session = start_quick_session(
            session_account_key, payload.profit_target,
            execution_mode=payload.execution_mode,
        )
        if payload.execution_mode == "BROKER_MONITOR_ONLY" and profile_id:
            ownership = bind_quick_session_ownership(session["id"], profile_id)
        else:
            ownership = None
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        "status": "success",
        "session": session,
        "ownership": ownership,
        "account_mode": (bridge.get("account_trade_mode") if payload.execution_mode == "BROKER_MONITOR_ONLY" else "VIRTUAL_DEMO"),
        "execution_enabled": False,
        "order_submission_enabled": False,
        "position_closure_enabled": False,
        "message": (
            "Virtual Demo Quick Trading session created."
            if session.get("execution_mode") == "VIRTUAL_DEMO"
            else "Broker Quick Trading session created. New orders are delivered only through the account-mode and risk gates."
        ),
    }


@router.post("/profiles/{profile_id}/sessions")
def create_broker_quick_session(profile_id: str, payload: QuickBrokerSessionStartRequest):
    """Start a broker-bound Quick session on the selected Demo or armed Live account."""
    binding = get_profile_broker(profile_id)
    bridge = get_bridge_status(profile_id)
    if not _execution_terminal(profile_id, binding, bridge):
        raise HTTPException(status_code=409, detail="A matching Demo terminal or explicitly armed Live terminal is required.")
    if str(bridge.get("account_currency") or "").upper() != "USD":
        raise HTTPException(status_code=409, detail="Broker Quick Trading currently requires a USD account.")
    account_id = "broker:" + profile_id + ":" + str(binding["broker"]) + ":" + str(binding["account_id"])
    try:
        session = start_quick_session(account_id, payload.profit_target, execution_mode="BROKER_MONITOR_ONLY")
        ownership = bind_quick_session_ownership(session["id"], profile_id)
    except ValueError as error:
        try:
            if "session" in locals():
                fail_quick_session(session["id"], str(error), all_session_positions_closed=True)
        except Exception:
            pass
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        "status": "success", "session": session, "ownership": ownership,
        "account_mode": bridge.get("account_trade_mode", "UNKNOWN"),
        "live_quick_execution_armed": read_live_quick_execution_permission(profile_id).get("armed") is True,
        "execution_enabled": True, "order_submission_enabled": False,
        "position_closure_enabled": True,
        "message": "Quick session started. Entries still require an approved, fresh KITT signal; positions are tracked by this session's immutable broker identity.",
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


@router.post("/sessions/{session_id}/execute-signal")
def execute_quick_session_signal(session_id: str, payload: QuickSessionEntryRequest):
    try:
        command = queue_quick_session_entry(payload.profile_id, session_id, payload.signal_id)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        "status": "accepted",
        "command": command,
        "quick_session_id": session_id,
        "account_mode": command.get("account_trade_mode", "BROKER_BOUND"),
        "order_submission_enabled": True,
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
        "demo_only": False,
        "live_order_submission_enabled": True,
    }

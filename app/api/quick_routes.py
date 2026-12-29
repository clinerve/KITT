from fastapi import APIRouter, HTTPException
import math
from pydantic import BaseModel, Field
from typing import Literal

from app.services.demo_account import get_account
from app.live.bridge import get_bridge_status
from app.live.accounts import get_profile_broker
from app.live.execution_commands import (
    BROKER_COMMANDS_ENABLED, BROKER_ORDER_SUBMISSION_ENABLED, QUICK_ENTRY_SUBMISSION_ENABLED, _execution_terminal, _position_management_terminal,
    ensure_no_unowned_pending_open_commands,
    queue_quick_session_entry,
    read_live_quick_execution_permission,
)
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

def _broker_execution_capabilities(
    session: dict | None, profile_id: str | None = None,
) -> dict:
    """Report terminal readiness separately from session-authorized execution."""
    disabled = {
        "execution_enabled": False,
        "order_submission_enabled": False,
        "position_closure_enabled": False,
        "broker_commands_enabled": bool(BROKER_COMMANDS_ENABLED),
        "terminal_ready": False,
        "entry_gate_ready": False,
        "demo_entry_armed": False,
        "live_quick_execution_armed": False,
    }
    if not profile_id and session:
        ownership = get_quick_session_ownership(str(session.get("id") or ""))
        profile_id = str((ownership or {}).get("profile_id") or "")
    if not profile_id:
        return disabled
    try:
        binding = get_profile_broker(profile_id)
        bridge = get_bridge_status(profile_id)
        management_ready = _position_management_terminal(profile_id, binding, bridge)
        entry_gate_ready = _execution_terminal(profile_id, binding, bridge)
        live_permission = (
            read_live_quick_execution_permission(profile_id, binding=binding, bridge=bridge)
            if bridge.get("account_trade_mode") == "REAL" else {"armed": False}
        )
    except (ValueError, KeyError, TypeError):
        return disabled

    has_broker_session = bool(
        session and session.get("execution_mode") == "BROKER_EXECUTION"
    )
    session_running = bool(has_broker_session and session.get("status") == "RUNNING")
    order_enabled = bool(
        BROKER_COMMANDS_ENABLED and BROKER_ORDER_SUBMISSION_ENABLED and QUICK_ENTRY_SUBMISSION_ENABLED and session_running and entry_gate_ready
    )
    closure_enabled = bool(
        BROKER_COMMANDS_ENABLED and has_broker_session and management_ready
        and session.get("status") in {"RUNNING", "CLOSING"}
    )
    return {
        "execution_enabled": order_enabled,
        "order_submission_enabled": order_enabled,
        "position_closure_enabled": closure_enabled,
        "broker_commands_enabled": bool(BROKER_COMMANDS_ENABLED),
        "terminal_ready": bool(management_ready),
        "entry_gate_ready": bool(entry_gate_ready),
        "demo_entry_armed": bridge.get("demo_entry_armed") is True,
        "live_quick_execution_armed": live_permission.get("armed") is True,
    }


class QuickSessionStartRequest(BaseModel):
    profit_target: float = Field(ge=10, le=500000, allow_inf_nan=False)
    execution_mode: Literal["VIRTUAL_DEMO", "BROKER_EXECUTION"] = "VIRTUAL_DEMO"
    profile_id: str | None = Field(default=None, min_length=1, max_length=80)
    profit_trailing_enabled: bool = False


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
    if payload.execution_mode == "BROKER_EXECUTION":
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
            or bridge.get("account_snapshot_usable") is not True
            or str(bridge.get("account_currency") or "").upper() != "USD"
            or bridge.get("broker") != broker_binding.get("broker")
            or str(bridge.get("account_id") or "") != str(broker_binding.get("account_id") or "")
            or str(bridge.get("server") or "").casefold() != str(broker_binding.get("server_name") or "").casefold()
        ):
            raise HTTPException(status_code=409, detail="A fresh authenticated, trading-enabled USD MT5 account is required.")
        if bridge.get("account_trade_mode") not in {"DEMO", "REAL"}:
            raise HTTPException(
                status_code=409,
                detail="KITT Live requires an MT5 account whose mode is explicitly reported as DEMO or REAL.",
            )
        existing_kitt_positions = [
            position for position in bridge.get("positions", [])
            if str(position.get("comment") or "").startswith(("KITT:", "KQ"))
        ]
        if existing_kitt_positions:
            raise HTTPException(
                status_code=409,
                detail="Close or reconcile existing KITT-managed positions before starting a new broker Quick session.",
            )
        try:
            ensure_no_unowned_pending_open_commands(profile_id, account_id)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        session_account_key = f"broker:{profile_id}:{account_id}"
    else:
        account = get_account(account_id)
        if not account or not account.get("enabled"):
            raise HTTPException(status_code=404, detail="An active KITT demo account is required.")
        if str(account.get("currency", "")).upper() != "USD":
            raise HTTPException(status_code=409, detail="Quick Trading currently requires a USD-denominated demo account.")
        session_account_key = account_id
        equity_reference = account.get("equity")
    if payload.execution_mode == "BROKER_EXECUTION":
        equity_reference = bridge.get("equity")
    if isinstance(equity_reference, bool):
        raise HTTPException(status_code=409, detail="A valid account equity snapshot is required to start Quick Trading.")
    try:
        equity_reference = float(equity_reference)
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(status_code=409, detail="A valid account equity snapshot is required to start Quick Trading.")
    if not math.isfinite(equity_reference) or equity_reference <= 0:
        raise HTTPException(status_code=409, detail="A valid positive account equity snapshot is required to start Quick Trading.")
    session = None
    try:
        session = start_quick_session(
            session_account_key, payload.profit_target,
            execution_mode=payload.execution_mode,
            equity_reference=equity_reference,
            profit_trailing_enabled=payload.profit_trailing_enabled,
        )
        if payload.execution_mode == "BROKER_EXECUTION" and profile_id:
            ownership = bind_quick_session_ownership(session["id"], profile_id)
        else:
            ownership = None
    except ValueError as error:
        if session is not None:
            try:
                fail_quick_session(session["id"], str(error), all_session_positions_closed=True)
            except Exception:
                pass
        raise HTTPException(status_code=409, detail=str(error)) from error
    broker_session = payload.execution_mode == "BROKER_EXECUTION"
    capabilities = _broker_execution_capabilities(session, profile_id) if broker_session else {
        "execution_enabled": False, "order_submission_enabled": False,
        "position_closure_enabled": False, "broker_commands_enabled": False,
        "demo_entry_armed": False, "live_quick_execution_armed": False,
    }
    return {
        "status": "success",
        "session": session,
        "ownership": ownership,
        "account_mode": (bridge.get("account_trade_mode") if broker_session else "VIRTUAL_DEMO"),
        **capabilities,
        "message": (
            "Virtual Demo Quick Trading session created."
            if session.get("execution_mode") == "VIRTUAL_DEMO"
            else "Broker Quick Trading session created. New orders are delivered only through the account-mode and risk gates."
        ),
    }


@router.get("/profiles/{profile_id}/sessions/latest")
def read_latest_broker_quick_session(profile_id: str):
    binding = get_profile_broker(profile_id)
    account_id = str(binding.get("account_id") or "")
    if not account_id:
        raise HTTPException(status_code=409, detail="No broker account is bound to this profile.")
    session_key = f"broker:{profile_id}:{account_id}"
    session = get_latest_quick_session(session_key)
    return {
        "status": "success", "session": session,
        **_broker_execution_capabilities(session, profile_id),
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


@router.get("/profiles/{profile_id}/sessions/active")
def read_active_broker_quick_session(profile_id: str):
    binding = get_profile_broker(profile_id)
    if not binding.get("broker") or not binding.get("account_id"):
        raise HTTPException(status_code=409, detail="No broker account is bound to this profile.")
    account_key = f"broker:{profile_id}:{binding['account_id']}"
    session = get_active_quick_session(account_key)
    return {
        "status": "success",
        "session": session,
        "account_mode": get_bridge_status(profile_id).get("account_trade_mode", "UNKNOWN"),
        **_broker_execution_capabilities(session, profile_id),
    }


@router.get("/sessions/{session_id}")
def read_quick_session(session_id: str):
    session = get_quick_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Quick Trading session was not found.")
    ownership = (
        get_quick_session_ownership(session_id)
        if session.get("execution_mode") == "BROKER_EXECUTION" else None
    )
    return {
        "status": "success",
        "session": session,
        **(
            _broker_execution_capabilities(session, (ownership or {}).get("profile_id"))
            if ownership else {
                "execution_enabled": False,
                "order_submission_enabled": False,
                "position_closure_enabled": False,
            }
        ),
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
    session = get_quick_session(session_id)
    return {
        "status": "success",
        "ownership": ownership,
        **_broker_execution_capabilities(session, payload.profile_id),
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
        **_broker_execution_capabilities(session, ownership["profile_id"]),
    }



@router.post("/sessions/{session_id}/reconcile")
def reconcile_quick_session_broker_pnl(session_id: str):
    try:
        result = reconcile_quick_session_pnl(session_id)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    session = result.get("session") or get_quick_session(session_id)
    ownership = get_quick_session_ownership(session_id)
    return {
        "status": "success",
        "reconciliation": result,
        **_broker_execution_capabilities(session, (ownership or {}).get("profile_id")),
    }


@router.post("/sessions/{session_id}/confirm-closure")
def confirm_quick_session_broker_closure(session_id: str):
    try:
        result = confirm_quick_session_closure(session_id)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    session = result.get("session") or get_quick_session(session_id)
    ownership = get_quick_session_ownership(session_id)
    return {
        "status": "success",
        "closure": result,
        **_broker_execution_capabilities(session, (ownership or {}).get("profile_id")),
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
    # This endpoint is also callable outside the 5-second scheduler cycle.
    # Re-run the independent position manager here so direct signal requests
    # cannot bypass a blocked or pending per-position exit.
    try:
        from app.services.quick_position_management import process_quick_session_position_exits
        position_exit = process_quick_session_position_exits(session_id)
    except Exception as error:
        raise HTTPException(
            status_code=409,
            detail=f"Quick position-management preflight is blocked: {str(error)[:220]}",
        ) from error
    close_decision = any(
        isinstance(item, dict) and item.get("decision") == "CLOSE"
        for item in position_exit.get("decisions", [])
    )
    if (
        position_exit.get("status") == "blocked"
        or position_exit.get("close_commands")
        or close_decision
        or position_exit.get("blocked_positions")
    ):
        raise HTTPException(
            status_code=409,
            detail="Quick entries are held while an owned-position exit is pending or position management is blocked.",
        )
    try:
        command = queue_quick_session_entry(payload.profile_id, session_id, payload.signal_id)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        "status": "queued",
        "command": command,
        "quick_session_id": session_id,
        "account_mode": command.get("account_trade_mode", "BROKER_BOUND"),
        "order_submission_enabled": bool(BROKER_COMMANDS_ENABLED),
        "execution_blocker": None if BROKER_COMMANDS_ENABLED else "BROKER_COMMANDS_DISABLED_DURING_VALIDATION",
        "broker_execution_status": "AWAITING_MT5_DELIVERY_AND_ACKNOWLEDGEMENT",
    }


@router.post("/sessions/{session_id}/process")
def process_broker_quick_session(session_id: str):
    """Reconcile target/deadline P/L and queue entries or closures for Demo/Live Quick positions."""
    try:
        result = process_quick_broker_session(session_id)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        "status": "success",
        **result,
        "demo_only": False,
        "execution_enabled": bool(result.get("order_submission_enabled")),
        "broker_commands_enabled": bool(BROKER_COMMANDS_ENABLED),
    }

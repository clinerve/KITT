from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from typing import Literal
from app.core.config import settings
from app.live.broker import get_live_integration_status
from app.live.bridge import (BridgeAuthenticationError, consume_bridge_nonce, get_bridge_status,
                             record_bridge_heartbeat, verify_bridge_signature)
from app.live.accounts import (DEFAULT_PROFILE_ID, bind_profile_broker, get_profile_broker,
                               list_broker_options, unbind_profile_broker)

router = APIRouter(prefix="/live-api", tags=["KITT LIVE Integration"])

class BrokerBindingRequest(BaseModel):
    broker: str
    account_id: str = Field(min_length=1, max_length=120)
    replace_existing: bool = False

class BridgeHeartbeatRequest(BaseModel):
    broker: Literal["EXNESS", "HEADWAY"]
    account_id: str = Field(min_length=1, max_length=120)
    terminal_connected: bool
    authenticated: bool
    trading_allowed: bool = False
    account_currency: str | None = Field(default=None, max_length=12)
    balance: float | None = None
    equity: float | None = None
    server: str | None = Field(default=None, max_length=120)
    platform: Literal["MT5"] = "MT5"

@router.get("/status")
def live_integration_status():
    return {"status": "success", "integration": get_live_integration_status()}

@router.post("/preflight")
def live_preflight():
    integration = get_live_integration_status()
    return {"status": "blocked", "ready": False, "order_submission_enabled": False, "integration": integration}

@router.get("/brokers")
def broker_options():
    return {"status": "success", **list_broker_options()}

@router.get("/profiles/{profile_id}/broker")
def read_profile_broker(profile_id: str = DEFAULT_PROFILE_ID):
    return {"status": "success", "binding": get_profile_broker(profile_id)}

@router.put("/profiles/{profile_id}/broker")
def select_profile_broker(profile_id: str, payload: BrokerBindingRequest):
    try:
        return {"status": "success",
                "binding": bind_profile_broker(profile_id=profile_id, broker=payload.broker,
                                               account_id=payload.account_id,
                                               replace_existing=payload.replace_existing),
                "connected": False, "order_submission_enabled": False,
                "message": "Broker account selected for this profile; adapter connection is not yet implemented."}
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error))

@router.delete("/profiles/{profile_id}/broker")
def clear_profile_broker(profile_id: str):
    return {"status": "success", "binding": unbind_profile_broker(profile_id)}

@router.get("/profiles/{profile_id}/bridge/status")
def read_bridge_status(profile_id: str):
    return {"status": "success", "bridge": get_bridge_status(profile_id)}

@router.post("/profiles/{profile_id}/bridge/heartbeat")
async def bridge_heartbeat(profile_id: str, payload: BridgeHeartbeatRequest, request: Request):
    timestamp = request.headers.get("X-KITT-Timestamp", "")
    nonce = request.headers.get("X-KITT-Nonce", "")
    signature = request.headers.get("X-KITT-Signature", "")
    raw_body = await request.body()
    try:
        verify_bridge_signature(settings.LIVE_BRIDGE_SHARED_SECRET, timestamp, nonce, request.method, request.url.path, raw_body, signature)
        consume_bridge_nonce(nonce)
    except BridgeAuthenticationError as error:
        raise HTTPException(status_code=401, detail=str(error))
    try:
        bridge = record_bridge_heartbeat(profile_id, payload)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error))
    return {"status": "accepted", "bridge": bridge, "order_submission_enabled": False,
            "message": "Signed bridge telemetry accepted. This endpoint cannot submit or authorize LIVE orders."}

@router.post("/orders")
def submit_live_order():
    raise HTTPException(status_code=503, detail={
        "code": "LIVE_BROKER_NOT_READY",
        "message": "LIVE order submission is disabled until broker adapters, authenticated account verification, live risk gates and reconciliation are implemented and verified."})

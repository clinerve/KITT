from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.live.broker import get_live_integration_status
from app.live.accounts import (
    DEFAULT_PROFILE_ID,
    bind_profile_broker,
    get_profile_broker,
    list_broker_options,
    unbind_profile_broker,
)

router = APIRouter(prefix="/live-api", tags=["KITT LIVE Integration"])


class BrokerBindingRequest(BaseModel):
    broker: str
    account_id: str = Field(min_length=1, max_length=120)
    replace_existing: bool = False


@router.get("/status")
def live_integration_status():
    return {"status": "success", "integration": get_live_integration_status()}


@router.post("/preflight")
def live_preflight():
    integration = get_live_integration_status()
    return {
        "status": "blocked",
        "ready": False,
        "order_submission_enabled": False,
        "integration": integration,
    }


@router.get("/brokers")
def broker_options():
    return {"status": "success", **list_broker_options()}


@router.get("/profiles/{profile_id}/broker")
def read_profile_broker(profile_id: str = DEFAULT_PROFILE_ID):
    return {"status": "success", "binding": get_profile_broker(profile_id)}


@router.put("/profiles/{profile_id}/broker")
def select_profile_broker(profile_id: str, payload: BrokerBindingRequest):
    try:
        return {
            "status": "success",
            "binding": bind_profile_broker(
                profile_id=profile_id,
                broker=payload.broker,
                account_id=payload.account_id,
                replace_existing=payload.replace_existing,
            ),
            "connected": False,
            "order_submission_enabled": False,
            "message": "Broker account selected for this profile; adapter connection is not yet implemented.",
        }
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error))


@router.delete("/profiles/{profile_id}/broker")
def clear_profile_broker(profile_id: str):
    return {"status": "success", "binding": unbind_profile_broker(profile_id)}


@router.post("/orders")
def submit_live_order():
    raise HTTPException(
        status_code=503,
        detail={
            "code": "LIVE_BROKER_NOT_READY",
            "message": "LIVE order submission is disabled until a broker adapter, authenticated account, risk gates and reconciliation are implemented and verified.",
        },
    )

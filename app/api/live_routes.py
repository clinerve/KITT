from fastapi import APIRouter, HTTPException

from app.live.broker import get_live_integration_status

router = APIRouter(prefix="/live-api", tags=["KITT LIVE Integration"])


@router.get("/status")
def live_integration_status():
    """Expose the actual LIVE integration readiness without claiming a connection."""
    return {
        "status": "success",
        "integration": get_live_integration_status(),
    }


@router.post("/preflight")
def live_preflight():
    """Report why LIVE cannot be enabled; this endpoint never submits an order."""
    integration = get_live_integration_status()
    return {
        "status": "blocked",
        "ready": False,
        "order_submission_enabled": False,
        "integration": integration,
    }


@router.post("/orders")
def submit_live_order():
    """Keep the order endpoint explicit but fail closed until a broker is verified."""
    raise HTTPException(
        status_code=503,
        detail={
            "code": "LIVE_BROKER_NOT_READY",
            "message": "LIVE order submission is disabled. Configure and verify a broker adapter, account, risk gates and reconciliation first.",
        },
    )

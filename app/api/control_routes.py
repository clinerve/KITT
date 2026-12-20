
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from typing import Literal



from app.services.demo_sizing_profile import (
    get_profile as get_demo_sizing_profile,
    save_profile as save_demo_sizing_profile,
)

from app.services.trading_control import (
    get_control,
    set_control,
    list_account_environments,
    select_account_environment,
)

from app.services.activity_log import (
    get_activity,
    activity_summary,
)

from app.services.demo_pending_queue import (
    submit_demo_request,
    submit_demo_setup,
    dispatch_pending_setups,
    list_queue,
)

from app.services.demo_position_monitor import (
    monitor_account_positions,
)

from app.services.demo_performance import (
    performance_report,
)


router = APIRouter(
    prefix="/control-api",
    tags=["KITT Control Centre"],
)


class ModeRequest(BaseModel):
    mode: str
    reason: str = "User changed operating mode"


class EnvironmentSelectionRequest(BaseModel):
    environment: str
    reason: str = "User changed account environment"


class DemoQueueRequest(BaseModel):
    account_id: str
    symbol: str
    direction: str
    quantity: float = Field(gt=0)
    quantity_unit: Literal["UNITS", "LOTS"] = "UNITS"
    entry_price: float = Field(gt=0)
    stop_loss: float = Field(gt=0)
    leverage: int = Field(ge=1, le=1000)
    target_price: float | None = Field(default=None, gt=0)


class DemoSetupDispatchRequest(BaseModel):
    quantity: float = Field(gt=0)
    leverage: int = Field(ge=1, le=1000)
    account_id: str | None = None


class DemoBatchDispatchRequest(BaseModel):
    quantity: float = Field(gt=0)
    leverage: int = Field(ge=1, le=1000)
    account_id: str | None = None
    limit: int = Field(default=20, ge=1, le=100)


class DemoSizingProfileRequest(BaseModel):
    account_id: str
    quantity: float = Field(default=0.01, gt=0, le=1.0)
    leverage: int = Field(default=1, ge=1, le=1000)
    max_concurrent_positions: int = Field(default=1, ge=1, le=5)
    max_setups_per_cycle: int = Field(default=5, ge=1, le=20)
    enabled: bool = False


class PositionMonitorRequest(BaseModel):
    account_id: str
    prices: dict[str, float]


@router.get("/mode")
def read_mode():
    return {
        "status": "success",
        "control": get_control(),
    }


@router.put("/mode")
def change_mode(payload: ModeRequest):
    try:
        return {
            "status": "success",
            "control": set_control(
                payload.mode,
                payload.reason,
            ),
        }

    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error),
        )


@router.get("/activity")
def read_activity(
    category: str | None = None,
    severity: str | None = None,
    limit: int = 100,
):
    return {
        "status": "success",
        "count": len(
            get_activity(category, severity, limit)
        ),
        "activity": get_activity(
            category,
            severity,
            limit,
        ),
        "summary": activity_summary(),
    }


@router.post("/demo-queue")
def submit_queue_request(payload: DemoQueueRequest):
    try:
        result = submit_demo_request(
            **payload.model_dump()
        )

        return {
            "status": "success",
            "result": result,
        }

    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error),
        )


@router.post("/demo-queue/from-setup/{setup_id}")
def dispatch_research_setup_to_demo(
    setup_id: str,
    payload: DemoSetupDispatchRequest,
):
    try:
        result = submit_demo_setup(
            setup_id=setup_id,
            quantity=payload.quantity,
            leverage=payload.leverage,
            account_id=payload.account_id,
        )
        return {
            "status": "success",
            "result": result,
            "execution_mode": "VIRTUAL_DEMO_ONLY",
            "broker_orders_enabled": False,
        }
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@router.post("/demo-queue/from-setup/{setup_id}/retry")
def retry_rejected_research_setup(
    setup_id: str,
    payload: DemoSetupDispatchRequest,
):
    try:
        result = submit_demo_setup(
            setup_id=setup_id,
            quantity=payload.quantity,
            leverage=payload.leverage,
            account_id=payload.account_id,
            retry_rejected=True,
        )
        return {
            "status": "success",
            "result": result,
            "execution_mode": "VIRTUAL_DEMO_ONLY",
            "broker_orders_enabled": False,
        }
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@router.post("/demo-queue/dispatch-pending")
def dispatch_pending_research_setups(payload: DemoBatchDispatchRequest):
    try:
        return dispatch_pending_setups(
            quantity=payload.quantity,
            leverage=payload.leverage,
            account_id=payload.account_id,
            limit=payload.limit,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@router.get("/demo-queue")
def read_demo_queue(
    account_id: str | None = None,
    limit: int = 100,
):
    return {
        "status": "success",
        "queue": list_queue(
            account_id,
            limit,
        ),
    }


@router.post("/positions/monitor")
def monitor_positions(payload: PositionMonitorRequest):
    try:
        return {
            "status": "success",
            "monitor": monitor_account_positions(
                payload.account_id,
                payload.prices,
            ),
        }

    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error),
        )


@router.get("/performance/{account_id}")
def read_performance(account_id: str):
    try:
        return {
            "status": "success",
            "report": performance_report(account_id),
        }

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Performance report failed: {str(error)}",
        )



@router.get("/environments")
def read_account_environments():
    return {
        "status": "success",
        **list_account_environments(),
    }


@router.put("/environments/select")
def change_account_environment(payload: EnvironmentSelectionRequest):
    try:
        return {
            "status": "success",
            **select_account_environment(
                payload.environment,
                payload.reason,
            ),
        }
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error))


@router.get("/demo-sizing-profile/{account_id}")
def read_demo_sizing_profile(account_id: str):
    try:
        return {
            "status": "success",
            "profile": get_demo_sizing_profile(account_id),
            "automatic_dispatch_enabled": False,
        }
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@router.put("/demo-sizing-profile")
def update_demo_sizing_profile(payload: DemoSizingProfileRequest):
    try:
        profile = save_demo_sizing_profile(**payload.model_dump())
        return {
            "status": "success",
            "profile": profile,
            "automatic_dispatch_enabled": False,
        }
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))

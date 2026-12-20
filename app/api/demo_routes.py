
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.demo_account import (
    create_demo_account,
    get_account,
    account_metrics,
    list_demo_positions,
    mark_simulated_position,
    close_simulated_position,
    account_history,
)
from app.services.demo_pending_queue import submit_demo_request
from app.services.learning import record_unobserved_demo_positions


router = APIRouter(
    prefix="/demo-api",
    tags=["Virtual Demo Account"],
)


class CreateAccountRequest(BaseModel):
    name: str = Field(
        default="KITT Demo Account",
        min_length=2,
        max_length=60,
    )
    starting_balance: float = Field(gt=0, le=100000000)
    currency: str = "USD"
    leverage_ceiling: int = Field(default=1000, ge=1, le=1000)
    max_position_risk_percent: float = Field(
        default=0.25,
        ge=0.1,
        le=0.25,
    )
    max_drawdown_percent: float = Field(
        default=10.0,
        ge=1.0,
        le=10.0,
    )


class OpenPositionRequest(BaseModel):
    symbol: str
    direction: str
    quantity: float = Field(gt=0)
    entry_price: float = Field(gt=0)
    leverage: int = Field(ge=1, le=1000)
    stop_loss: float = Field(gt=0)
    target_price: float | None = Field(default=None, gt=0)


class MarkPositionRequest(BaseModel):
    current_price: float = Field(gt=0)


class ClosePositionRequest(BaseModel):
    close_price: float = Field(gt=0)
    reason: str = Field(
        default="MANUAL_SIMULATION_CLOSE",
        max_length=100,
    )


@router.post("/accounts")
def create_account(payload: CreateAccountRequest):
    try:
        account = create_demo_account(**payload.model_dump())
        return {
            "status": "success",
            "account": account,
        }
    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error),
        )


@router.get("/accounts/current")
def current_account():
    account = get_account()

    if not account:
        return {
            "status": "not_configured",
            "account": None,
        }

    return {
        "status": "success",
        "account": account,
        "metrics": account_metrics(account["id"]),
    }


@router.get("/accounts/{account_id}/metrics")
def account_metrics_route(account_id: str):
    try:
        return {
            "status": "success",
            "metrics": account_metrics(account_id),
        }
    except ValueError as error:
        raise HTTPException(
            status_code=404,
            detail=str(error),
        )


@router.get("/accounts/{account_id}/positions")
def account_positions(
    account_id: str,
    status: str = "OPEN",
):
    try:
        return {
            "status": "success",
            "positions": list_demo_positions(
                account_id,
                status,
            ),
        }
    except ValueError as error:
        raise HTTPException(
            status_code=404,
            detail=str(error),
        )


@router.post("/accounts/{account_id}/positions")
def create_simulated_position(
    account_id: str,
    payload: OpenPositionRequest,
):
    """
    All simulated position requests pass through the central queue.
    The queue enforces the operating permission and risk assessment.
    """
    try:
        result = submit_demo_request(
            account_id=account_id,
            **payload.model_dump(),
        )

        if result.get("status") == "REJECTED":
            raise HTTPException(
                status_code=409,
                detail=result.get(
                    "reason",
                    result.get("risk_assessment", {}).get(
                        "reason",
                        "Simulated position request rejected.",
                    ),
                ),
            )

        return {
            "status": "success",
            "result": result,
        }

    except HTTPException:
        raise
    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error),
        )


@router.patch("/positions/{position_id}/mark")
def mark_position(
    position_id: str,
    payload: MarkPositionRequest,
):
    try:
        return {
            "status": "success",
            "result": mark_simulated_position(
                position_id,
                payload.current_price,
            ),
        }
    except ValueError as error:
        raise HTTPException(
            status_code=404,
            detail=str(error),
        )


@router.post("/positions/{position_id}/close")
def close_position(
    position_id: str,
    payload: ClosePositionRequest,
):
    try:
        return close_simulated_position(
            position_id,
            payload.close_price,
            payload.reason,
        )
    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error),
        )


@router.get("/accounts/{account_id}/history")
def account_history_route(
    account_id: str,
    limit: int = 100,
):
    return {
        "status": "success",
        "history": account_history(
            account_id,
            limit,
        ),
    }


@router.post("/learning/sync")
def sync_demo_learning(limit: int = 500):
    """Recover closed DEMO outcomes whose first learning-ingestion attempt failed."""
    try:
        return {
            "status": "success",
            "sync": record_unobserved_demo_positions(limit=limit),
        }
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))

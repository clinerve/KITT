from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.research_worker import research_worker_manager
from app.services.research_jobs import (
    cancel_research_job,
    create_research_job,
    execute_research_job,
    get_research_job,
    list_research_jobs,
    recover_stale_research_jobs,
    renew_research_job_lease,
    get_research_job_metrics,
    list_research_job_checkpoint_events,
    get_research_job_recovery_status,
    list_research_job_recoveries,
)
from app.services.research_phase_artifacts import (
    get_research_phase_recovery_plan,
    list_research_phase_artifacts,
    audit_research_phase_artifact_lineage,
)

from app.services.research_artifact_storage import get_research_artifact_storage_report
from app.services.research_recovery_analytics import get_research_recovery_analytics

from app.services.research_workers import (
    list_research_workers, reconcile_research_workers, list_research_worker_events,
)

router = APIRouter(prefix="/research-jobs", tags=["Research Jobs"])


class ResearchJobRequest(BaseModel):
    symbol: str = Field(min_length=3, max_length=12)
    timeframe: str = "H1"
    candle_limit: int = Field(default=300, ge=30, le=2000)
    idempotency_key: str | None = Field(default=None, max_length=160)
    max_attempts: int = Field(default=3, ge=1, le=5)


@router.post("", status_code=202)
def submit_research_job(request: ResearchJobRequest):
    try:
        return create_research_job(
            request.symbol, request.timeframe, request.candle_limit,
            request.idempotency_key, request.max_attempts,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/workers")
def research_worker_status():
    return research_worker_manager.status()


@router.get("/workers/reconciliation")
def research_worker_reconciliation(stale_after_seconds: int = 180):
    try:
        return reconcile_research_workers(stale_after_seconds)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/workers/events")
def research_worker_events(worker_id: str | None = None, limit: int = 100):
    try:
        return list_research_worker_events(worker_id, limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/workers/registry")
def research_worker_registry(stale_after_seconds: int = 180):
    try:
        return list_research_workers(stale_after_seconds)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/recoveries")
def research_job_recoveries(job_id: str | None = None, limit: int = 100):
    try:
        return list_research_job_recoveries(job_id, limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/metrics")
def research_job_metrics():
    return get_research_job_metrics()


class LeaseHeartbeatRequest(BaseModel):
    lease_token: str = Field(min_length=1, max_length=64)
    lease_seconds: int = Field(default=900, ge=30, le=3600)


@router.post("/{job_id}/heartbeat")
def heartbeat_job(job_id: str, request: LeaseHeartbeatRequest):
    try:
        return renew_research_job_lease(job_id, request.lease_token, request.lease_seconds)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.get("")
def research_jobs(status: str | None = None, limit: int = 50):
    try:
        return {"items": list_research_jobs(status=status, limit=limit)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/{job_id}")
def research_job_detail(job_id: str):
    result = get_research_job(job_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Research job not found.")
    return result


@router.get("/{job_id}/recovery")
def research_job_recovery_status(job_id: str):
    result = get_research_job_recovery_status(job_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Research job not found.")
    return result


@router.get("/{job_id}/phase-artifacts")
def research_job_phase_artifacts(job_id: str, include_payload: bool = False):
    result = list_research_phase_artifacts(job_id, include_payload=include_payload)
    if result is None:
        raise HTTPException(status_code=404, detail="Research job not found.")
    return result


@router.get("/{job_id}/artifact-lineage")
def research_job_artifact_lineage(job_id: str):
    result = audit_research_phase_artifact_lineage(job_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Research job not found.")
    return result


@router.get("/{job_id}/recovery-plan")
def research_job_phase_recovery_plan(job_id: str):
    result = get_research_phase_recovery_plan(job_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Research job not found.")
    return result


@router.get("/{job_id}/checkpoint-events")
def research_job_checkpoint_events(job_id: str, limit: int = 100):
    try:
        if get_research_job(job_id) is None:
            raise HTTPException(status_code=404, detail="Research job not found.")
        return list_research_job_checkpoint_events(job_id, limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/{job_id}/execute")
def execute_job(job_id: str):
    try:
        return execute_research_job(job_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.post("/{job_id}/cancel")
def cancel_job(job_id: str):
    result = cancel_research_job(job_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Research job not found.")
    return result


@router.post("/maintenance/recover-stale")
def recover_stale_jobs():
    return recover_stale_research_jobs()


@router.get("/maintenance/artifact-storage")
def research_artifact_storage_report(job_id: str | None = None):
    result = get_research_artifact_storage_report(job_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Research job not found.")
    return result


@router.get("/maintenance/recovery-analytics")
def research_recovery_analytics(job_id: str | None = None, limit: int = 100):
    try:
        result = get_research_recovery_analytics(job_id=job_id, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if result is None:
        raise HTTPException(status_code=404, detail="Research job not found.")
    return result

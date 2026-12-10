
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from app.services.activity_log import (
    get_activity,
    activity_summary,
)


router = APIRouter(
    prefix="/activity-api",
    tags=["Activity Centre"],
)


@router.get("/events")
def activity_events(
    category: str | None = None,
    severity: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
):
    try:
        items = get_activity(
            category=category,
            severity=severity,
            limit=limit,
        )

        return {
            "status": "success",
            "count": len(items),
            "items": items,
        }

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc),
        )


@router.get("/summary")
def activity_overview():
    return {
        "status": "success",
        "summary": activity_summary(),
    }

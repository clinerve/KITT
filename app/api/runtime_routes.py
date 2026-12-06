
from fastapi import APIRouter

from app.services.runtime_monitor import get_runtime_report


router = APIRouter(
    prefix="/runtime-api",
    tags=["Runtime Monitoring"],
)


@router.get("/health")
def runtime_health():
    return get_runtime_report()

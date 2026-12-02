
from fastapi import APIRouter

from app.core.config import settings
from app.services.health import get_system_health

from app.db.database import (
    get_database_health,
    get_database_summary
)

router = APIRouter()


@router.get("/")
def home():
    return {
        "name": settings.APP_NAME,
        "version": settings.VERSION,
        "status": "operational",
        "trading_mode": settings.TRADING_MODE
    }


@router.get("/health")
def health():
    return get_system_health()


@router.get("/system/info")
def system_info():
    return {
        "application": settings.APP_NAME,
        "version": settings.VERSION,
        "environment": settings.ENVIRONMENT,
        "trading_mode": settings.TRADING_MODE,
        "execution_enabled": False
    }


@router.get("/database/health")
def database_health():
    return get_database_health()


@router.get("/database/summary")
def database_summary():
    return get_database_summary()

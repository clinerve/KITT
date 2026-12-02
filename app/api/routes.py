from fastapi import APIRouter
from app.core.config import settings
from app.services.health import get_system_health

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

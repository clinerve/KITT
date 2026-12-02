from fastapi import FastAPI
from app.core.config import settings
from app.api.routes import router

app = FastAPI(
    title=settings.APP_NAME,
    version=settings.VERSION,
    description=(
        "Independent algorithmic market "
        "research and paper trading system."
    )
)

app.include_router(router)


@app.get("/status")
def status():
    return {
        "system": "KITT",
        "status": "online",
        "version": settings.VERSION,
        "mode": "paper_only"
    }

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse

from app.core.config import settings
from app.api.routes import router
from app.db.database import initialize_database

app = FastAPI(
    title=settings.APP_NAME,
    version=settings.VERSION,
    description=(
        "Independent algorithmic market "
        "research and paper trading system."
    )
)


@app.on_event("startup")
def startup_event():
    initialize_database()


app.include_router(router)


@app.get("/status")
def status():
    return {
        "system": "KITT",
        "status": "online",
        "version": settings.VERSION,
        "mode": "paper_only"
    }


@app.get("/dashboard")
def dashboard():
    dashboard_file = (
        Path(__file__).parent / "static" / "index.html"
    )

    return FileResponse(dashboard_file)

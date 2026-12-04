from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse

from app.core.config import settings
from app.api.routes import router

from app.db.database import initialize_database
from app.execution.schema import initialize_execution_schema

from app.services.learning import initialize_learning_schema
from app.services.feedback import initialize_feedback_schema
from app.services.walk_forward import initialize_walk_forward_schema

from app.intelligence.research_schema import initialize_research_schema
from app.intelligence.backtest_schema import initialize_backtest_schema
from app.intelligence.research_backtest_schema import (
    initialize_research_backtest_schema,
)
from app.intelligence.research_comparison_schema import (
    initialize_research_comparison_schema,
)
from app.intelligence.backtest_validation_schema import (
    initialize_backtest_validation_schema,
)

app = FastAPI(
    title=settings.APP_NAME,
    version=settings.VERSION,
    description=(
        "Independent algorithmic market "
        "research and paper trading system."
    ),
)


@app.on_event("startup")
def startup_event():
    initialize_database()
    initialize_execution_schema()
    initialize_learning_schema()
    initialize_feedback_schema()
    initialize_walk_forward_schema()
    initialize_research_schema()
    initialize_backtest_schema()
    initialize_research_backtest_schema()
    initialize_research_comparison_schema()
    initialize_backtest_validation_schema()


app.include_router(router)


@app.get("/status")
def status():
    return {
        "system": "KITT",
        "status": "online",
        "version": settings.VERSION,
        "mode": "paper_only",
    }


@app.get("/dashboard")
def dashboard():
    dashboard_file = Path(__file__).parent / "static" / "index.html"
    return FileResponse(dashboard_file)
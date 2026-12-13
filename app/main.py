
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.core.config import settings

from app.db.database import initialize_database
from app.execution.schema import initialize_execution_schema

from app.intelligence.research_schema import (
    initialize_research_schema,
)
from app.intelligence.backtest_schema import (
    initialize_backtest_schema,
)
from app.intelligence.research_backtest_schema import (
    initialize_research_backtest_schema,
)
from app.intelligence.research_comparison_schema import (
    initialize_research_comparison_schema,
)
from app.intelligence.backtest_validation_schema import (
    initialize_backtest_validation_schema,
)
from app.services.research_experiments import initialize_research_experiment_schema
from app.services.dataset_versions import initialize_dataset_version_schema
from app.services.research_audit import initialize_research_audit_schema

from app.services.learning import initialize_learning_schema
from app.services.feedback import initialize_feedback_schema
from app.services.walk_forward import initialize_walk_forward_schema
from app.services.setup_lifecycle import initialise_setup_lifecycle
from app.services.activity_log import initialise_activity_schema
from app.services.feed_monitor import initialise_feed_monitor
from app.services.research_jobs import initialize_research_jobs_schema
from app.services.research_worker import research_worker_manager
from app.services.research_schedule_worker import research_schedule_worker
from app.services.quick_trading import initialise_quick_session_schema
from app.services.quick_session_ownership import initialise_quick_ownership_schema
from app.services.long_trading_ownership import initialise_long_trading_schema

from app.api.routes import router
from app.api.dashboard import router as dashboard_router
from app.api.setup_routes import router as setup_router
from app.api.demo_routes import router as demo_router
from app.api.control_routes import router as control_router
from app.api.research_routes import router as research_router
from app.api.feed_routes import router as feed_router
from app.api.orchestrator_routes import router as orchestrator_router
from app.api.runtime_routes import router as runtime_router
from app.api.scheduler_routes import router as scheduler_router
from app.api.activity_routes import router as activity_router
from app.api.live_routes import router as live_router
from app.live.accounts import initialise_broker_profile_schema
from app.live.bridge import initialise_live_bridge_schema
from app.live.pairing import initialise_terminal_pairing_schema
from app.live.signal_delivery import initialise_signal_delivery_schema
from app.live.execution_commands import initialise_execution_command_schema
from app.api.research_job_routes import router as research_job_router
from app.api.quick_routes import router as quick_router


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize persistent services once and always stop managed workers."""

    initialize_database()
    initialize_execution_schema()
    initialise_broker_profile_schema()
    initialise_live_bridge_schema()
    initialise_terminal_pairing_schema()
    initialise_signal_delivery_schema()
    initialise_execution_command_schema()
    initialise_quick_session_schema()
    initialise_quick_ownership_schema()
    initialise_long_trading_schema()

    initialize_learning_schema()
    initialize_feedback_schema()
    initialize_walk_forward_schema()

    initialize_research_schema()
    initialize_backtest_schema()
    initialize_research_backtest_schema()
    initialize_research_comparison_schema()
    initialize_backtest_validation_schema()
    initialize_research_experiment_schema()
    initialize_dataset_version_schema()
    initialize_research_audit_schema()

    initialise_setup_lifecycle()
    initialise_activity_schema()
    initialise_feed_monitor()
    initialize_research_jobs_schema()
    research_schedule_worker.start()
    if settings.RESEARCH_WORKERS_ENABLED:
        research_worker_manager.worker_count = settings.RESEARCH_WORKER_COUNT
        research_worker_manager.poll_interval_seconds = settings.RESEARCH_WORKER_POLL_SECONDS
        research_worker_manager.start()

    try:
        yield
    finally:
        research_schedule_worker.stop()
        if settings.RESEARCH_WORKERS_ENABLED:
            research_worker_manager.stop(settings.RESEARCH_WORKER_SHUTDOWN_SECONDS)


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.VERSION,
    description=(
        "Independent algorithmic market research, "
        "market monitoring and paper-trading research system."
    ),
    lifespan=lifespan,
)


STATIC_DIR = Path(__file__).parent / "static"
app.mount(
    "/static",
    StaticFiles(directory=STATIC_DIR),
    name="static",
)


app.include_router(router)
app.include_router(dashboard_router)
app.include_router(setup_router)
app.include_router(demo_router)
app.include_router(control_router)
app.include_router(research_router)
app.include_router(feed_router)
app.include_router(orchestrator_router)
app.include_router(runtime_router)
app.include_router(scheduler_router)
app.include_router(activity_router)
app.include_router(live_router)
app.include_router(research_job_router)
app.include_router(quick_router)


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
    dashboard_file = (
        Path(__file__).parent
        / "static"
        / "index.html"
    )

    return FileResponse(dashboard_file)


@app.get("/dashboard/v2")
def dashboard_v2():
    dashboard_file = (
        Path(__file__).parent
        / "static"
        / "v2"
        / "index.html"
    )

    return FileResponse(dashboard_file)

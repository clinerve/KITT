import asyncio
from types import SimpleNamespace

import app.main as main


INITIALIZERS = (
    "initialize_database",
    "initialize_execution_schema",
    "initialize_learning_schema",
    "initialize_feedback_schema",
    "initialize_walk_forward_schema",
    "initialize_research_schema",
    "initialize_backtest_schema",
    "initialize_research_backtest_schema",
    "initialize_research_comparison_schema",
    "initialize_backtest_validation_schema",
    "initialize_research_experiment_schema",
    "initialize_dataset_version_schema",
    "initialize_research_audit_schema",
    "initialise_setup_lifecycle",
    "initialise_activity_schema",
    "initialise_feed_monitor",
    "initialize_research_jobs_schema",
)


def test_lifespan_initializes_services_and_stops_schedule_worker(monkeypatch):
    calls = []

    for name in INITIALIZERS:
        monkeypatch.setattr(
            main,
            name,
            lambda name=name: calls.append(name),
        )

    schedule_worker = SimpleNamespace(
        start=lambda: calls.append("schedule_start"),
        stop=lambda: calls.append("schedule_stop"),
    )
    research_worker = SimpleNamespace(
        worker_count=0,
        poll_interval_seconds=0,
        start=lambda: calls.append("research_start"),
        stop=lambda timeout: calls.append(("research_stop", timeout)),
    )
    monkeypatch.setattr(main, "research_schedule_worker", schedule_worker)
    monkeypatch.setattr(main, "research_worker_manager", research_worker)
    monkeypatch.setattr(
        main,
        "settings",
        SimpleNamespace(
            RESEARCH_WORKERS_ENABLED=False,
            RESEARCH_WORKER_COUNT=2,
            RESEARCH_WORKER_POLL_SECONDS=3,
            RESEARCH_WORKER_SHUTDOWN_SECONDS=5,
        ),
    )

    async def exercise():
        async with main.app.router.lifespan_context(main.app):
            assert calls == [*INITIALIZERS, "schedule_start"]
        assert calls[-1] == "schedule_stop"

    asyncio.run(exercise())


def test_lifespan_starts_and_stops_enabled_research_workers(monkeypatch):
    calls = []

    for name in INITIALIZERS:
        monkeypatch.setattr(main, name, lambda name=name: calls.append(name))

    schedule_worker = SimpleNamespace(
        start=lambda: calls.append("schedule_start"),
        stop=lambda: calls.append("schedule_stop"),
    )
    research_worker = SimpleNamespace(
        worker_count=0,
        poll_interval_seconds=0,
        start=lambda: calls.append("research_start"),
        stop=lambda timeout: calls.append(("research_stop", timeout)),
    )
    monkeypatch.setattr(main, "research_schedule_worker", schedule_worker)
    monkeypatch.setattr(main, "research_worker_manager", research_worker)
    monkeypatch.setattr(
        main,
        "settings",
        SimpleNamespace(
            RESEARCH_WORKERS_ENABLED=True,
            RESEARCH_WORKER_COUNT=4,
            RESEARCH_WORKER_POLL_SECONDS=7,
            RESEARCH_WORKER_SHUTDOWN_SECONDS=11,
        ),
    )

    async def exercise():
        async with main.app.router.lifespan_context(main.app):
            assert calls[-2:] == ["schedule_start", "research_start"]
            assert research_worker.worker_count == 4
            assert research_worker.poll_interval_seconds == 7
        assert calls[-2:] == ["schedule_stop", ("research_stop", 11)]

    asyncio.run(exercise())

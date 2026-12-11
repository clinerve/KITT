import pytest

from app.services import research_scheduler
from app.services.research_schedule_worker import ResearchScheduleWorker


def setup_db(tmp_path, monkeypatch):
    monkeypatch.setattr(research_scheduler, "DB_PATH", tmp_path / "scheduler.db")


def stub_quick_demo(monkeypatch, result=None):
    monkeypatch.setattr(
        "app.services.research_schedule_worker._quick_demo_market_source",
        lambda: "mt5_bridge:headway:6475712",
    )
    monkeypatch.setattr(
        "app.services.quick_demo_runtime.process_active_quick_demo_sessions",
        lambda *, source: result or {
            "status": "completed", "sessions_considered": 0, "results": [],
            "broker_orders_enabled": False,
        },
    )


def test_schedule_validates_identity_and_interval(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="instrument"):
        research_scheduler.configure_schedule("GBPUSD", "H1", True)
    with pytest.raises(ValueError, match="between 5 and 1440"):
        research_scheduler.configure_schedule("EURUSD", "H1", True, 2)
    with pytest.raises(ValueError, match="boolean"):
        research_scheduler.configure_schedule("EURUSD", "H1", 1)


def test_due_schedule_is_claimed_before_research(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    research_scheduler.configure_schedule("EURUSD", "H1", True, 5)
    calls = []
    monkeypatch.setattr(
        research_scheduler, "run_research_cycle",
        lambda **kwargs: calls.append(kwargs) or {"status": "completed"},
    )
    monkeypatch.setattr(
        "app.services.setup_engine.monitor_and_refresh_setups",
        lambda *args, **kwargs: {"status": "completed", "invalidated": []},
    )
    result = research_scheduler.run_scheduled_research("eurusd", "h1", 300)
    assert result["status"] == "completed"
    assert result["setup_monitor"]["status"] == "completed"
    assert len(calls) == 1
    with pytest.raises(ValueError, match="interval has not elapsed"):
        research_scheduler.run_scheduled_research("EURUSD", "H1", 300)


def test_failed_schedule_run_releases_interval_claim(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    research_scheduler.configure_schedule("EURUSD", "H1", True, 5)

    def fail(**kwargs):
        raise RuntimeError("temporary research failure")

    monkeypatch.setattr(research_scheduler, "run_research_cycle", fail)
    with pytest.raises(RuntimeError, match="temporary"):
        research_scheduler.run_scheduled_research("EURUSD", "H1", 300)
    assert research_scheduler.get_schedules()[0]["last_run_at"] is None


def test_schedule_worker_polls_enabled_schedules(monkeypatch):
    stub_quick_demo(monkeypatch)
    calls = []
    monkeypatch.setattr(
        "app.services.research_schedule_worker.get_schedules",
        lambda: [
            {"symbol": "EURUSD", "timeframe": "H1", "enabled": 1},
            {"symbol": "XAUUSD", "timeframe": "M15", "enabled": 0},
        ],
    )
    monkeypatch.setattr(
        "app.services.research_schedule_worker.run_scheduled_research",
        lambda symbol, timeframe, limit: calls.append((symbol, timeframe, limit))
        or {"status": "completed"},
    )
    monkeypatch.setattr(
        "app.services.demo_position_monitor.monitor_current_demo_account_positions",
        lambda **kwargs: {"status": "no_open_positions", "positions_checked": 0},
    )
    worker = ResearchScheduleWorker()
    result = worker.poll_once()
    assert result["checked"] == 2
    assert len(calls) == 1
    assert calls[0][:2] == ("EURUSD", "H1")
    assert worker.status()["cycles_started"] == 1


def test_schedule_worker_rejects_unsafe_configuration():
    with pytest.raises(ValueError):
        ResearchScheduleWorker(poll_interval_seconds=1)


def test_worker_exposes_successful_poll_health(monkeypatch):
    stub_quick_demo(monkeypatch)
    monkeypatch.setattr(
        "app.services.research_schedule_worker.get_schedules",
        lambda: [],
    )
    monkeypatch.setattr(
        "app.services.demo_position_monitor.monitor_current_demo_account_positions",
        lambda **kwargs: {"status": "no_open_positions", "positions_checked": 0},
    )
    worker = ResearchScheduleWorker()
    result = worker.poll_once()
    status = worker.status()
    assert result["checked"] == 0
    assert status["last_poll_at"] is not None
    assert status["last_successful_poll_at"] is not None
    assert status["last_error"] is None


def test_worker_runs_demo_position_monitor_even_without_research_schedules(monkeypatch):
    stub_quick_demo(monkeypatch)
    calls = []
    monkeypatch.setattr(
        "app.services.research_schedule_worker.get_schedules",
        lambda: [],
    )
    monkeypatch.setattr(
        "app.services.demo_position_monitor.monitor_current_demo_account_positions",
        lambda **kwargs: calls.append(kwargs) or {
            "status": "no_open_positions", "positions_checked": 0,
            "broker_orders_enabled": False,
        },
    )
    worker = ResearchScheduleWorker()
    result = worker.poll_once()
    status = worker.status()
    assert result["checked"] == 0
    assert calls == [{"source": "mt5_bridge:headway:6475712"}]
    assert status["position_monitor_cycles"] == 1
    assert status["position_monitor_failures"] == 0
    assert status["last_position_monitor_result"]["status"] == "no_open_positions"


def test_worker_processes_quick_demo_sessions_with_selected_fresh_bridge_source(monkeypatch):
    calls = []
    stub_quick_demo(monkeypatch, {
        "status": "completed",
        "sessions_considered": 1,
        "sessions_completed": 1,
        "results": [{"status": "completed"}],
        "broker_orders_enabled": False,
    })
    monkeypatch.setattr(
        "app.services.research_schedule_worker.get_schedules", lambda: [],
    )
    monkeypatch.setattr(
        "app.services.demo_position_monitor.monitor_current_demo_account_positions",
        lambda **kwargs: {"status": "no_open_positions", "positions_checked": 0},
    )
    monkeypatch.setattr(
        "app.services.quick_demo_runtime.process_active_quick_demo_sessions",
        lambda *, source: calls.append(source) or {
            "status": "completed", "sessions_considered": 1,
            "sessions_completed": 1, "results": [{"status": "completed"}],
            "broker_orders_enabled": False,
        },
    )
    worker = ResearchScheduleWorker()
    result = worker.poll_once()
    status = worker.status()
    assert calls == ["mt5_bridge:headway:6475712"]
    assert result["quick_demo"]["sessions_considered"] == 1
    assert status["quick_demo_cycles"] == 1
    assert status["quick_demo_failures"] == 0
    assert status["last_quick_demo_at"] is not None


def test_worker_marks_quick_demo_session_errors_as_failed_poll(monkeypatch):
    stub_quick_demo(monkeypatch, {
        "status": "completed",
        "sessions_considered": 1,
        "results": [{"status": "error", "session_id": "session-1"}],
        "broker_orders_enabled": False,
    })
    monkeypatch.setattr(
        "app.services.research_schedule_worker.get_schedules", lambda: [],
    )
    monkeypatch.setattr(
        "app.services.demo_position_monitor.monitor_current_demo_account_positions",
        lambda **kwargs: {"status": "no_open_positions", "positions_checked": 0},
    )
    worker = ResearchScheduleWorker()
    worker.poll_once()
    status = worker.status()
    assert status["quick_demo_failures"] == 1
    assert status["last_successful_poll_at"] is None
    assert "Quick Demo sessions failed" in status["last_error"]

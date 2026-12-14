import pytest

from app.services import research_scheduler
from app.services.research_schedule_worker import ResearchScheduleWorker
from app.services import research_schedule_worker as worker_module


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
    monkeypatch.setattr(
        "app.services.quick_session_ownership.process_active_quick_broker_sessions",
        lambda: {
            "status": "completed", "sessions_considered": 0,
            "sessions_completed": 0, "results": [],
            "order_submission_enabled": False,
            "demo_position_management_enabled": True,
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
        lambda **kwargs: calls.append(kwargs) or {"status": "completed", "setup_monitor": {"status": "completed"}},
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
        lambda symbol, timeframe, limit, source=None: calls.append((symbol, timeframe, limit, source))
        or {"status": "completed", "setup_monitor": {"status": "completed"}},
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
    assert calls[0][3] == "mt5_bridge:headway:6475712"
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
    assert "Quick Demo sessions could not be fully monitored" in status["last_error"]



def test_quick_demo_dispatch_requires_active_virtual_session_and_uses_risk_checked_queue(monkeypatch):
    from app.services import (
        demo_account, quick_trading, quick_demo_runtime,
        demo_sizing_profile, demo_pending_queue,
    )

    account = {"id": "demo-1", "enabled": True}
    session = {"id": "quick-1", "account_id": "demo-1",
               "status": "RUNNING", "execution_mode": "VIRTUAL_DEMO"}
    monkeypatch.setattr(demo_account, "get_account", lambda: account)
    monkeypatch.setattr(quick_trading, "get_active_quick_session", lambda _account_id: session)
    monkeypatch.setattr(
        quick_demo_runtime, "quick_demo_session_feed_ready",
        lambda _session_id, *, source: (True, {}),
    )
    monkeypatch.setattr(
        demo_sizing_profile, "get_profile",
        lambda _account_id: {"enabled": True, "quantity": 0.01, "leverage": 5},
    )
    calls = []
    monkeypatch.setattr(
        demo_pending_queue, "submit_demo_setup",
        lambda **kwargs: calls.append(kwargs) or {"status": "PROCESSED"},
    )

    result = worker_module._dispatch_quick_demo_setup(
        {"id": "setup-1", "status": "PENDING", "source": "mt5_bridge:headway:6475712"},
        source="mt5_bridge:headway:6475712",
    )

    assert result["status"] == "dispatched"
    assert result["execution_mode"] == "VIRTUAL_DEMO_ONLY"
    assert result["broker_orders_enabled"] is False
    assert calls == [{
        "setup_id": "setup-1", "quantity": 0.01, "leverage": 5,
        "account_id": "demo-1", "quick_session_id": "quick-1",
        "expected_source": "mt5_bridge:headway:6475712",
    }]


def test_quick_demo_dispatch_does_not_fall_back_to_general_demo_without_session(monkeypatch):
    from app.services import demo_account, quick_trading, demo_pending_queue

    monkeypatch.setattr(
        demo_account, "get_account",
        lambda: {"id": "demo-1", "enabled": True},
    )
    monkeypatch.setattr(quick_trading, "get_active_quick_session", lambda _account_id: None)
    monkeypatch.setattr(
        demo_pending_queue, "submit_demo_setup",
        lambda **kwargs: pytest.fail("Must not dispatch outside Quick Trading."),
    )

    result = worker_module._dispatch_quick_demo_setup(
        {
            "id": "setup-2", "status": "PENDING",
            "source": "mt5_bridge:headway:6475712",
        },
        source="mt5_bridge:headway:6475712",
    )

    assert result["status"] == "no_running_virtual_demo_session"


def test_worker_dispatches_only_persisted_replacement_after_session_guard(monkeypatch):
    events = []
    stub_quick_demo(monkeypatch)
    monkeypatch.setattr(
        "app.services.quick_demo_runtime.process_active_quick_demo_sessions",
        lambda *, source: events.append("session_guard") or {
            "status": "completed", "sessions_considered": 1,
            "results": [{"status": "running"}], "broker_orders_enabled": False,
        },
    )
    monkeypatch.setattr(
        "app.services.research_schedule_worker.get_schedules",
        lambda: [{"symbol": "EURUSD", "timeframe": "M5", "enabled": 1}],
    )
    monkeypatch.setattr(
        "app.services.research_schedule_worker.run_scheduled_research",
        lambda *_args, **_kwargs: events.append("research") or {
            "status": "completed",
            "setup_monitor": {
                "status": "completed",
                "replacement": {
                    "id": "setup-3", "status": "PENDING",
                    "source": "mt5_bridge:headway:6475712",
                },
            },
        },
    )
    monkeypatch.setattr(
        worker_module, "_dispatch_quick_demo_setup",
        lambda setup, *, source: events.append("dispatch") or {"status": "dispatched"},
    )
    monkeypatch.setattr(
        "app.services.demo_position_monitor.monitor_current_demo_account_positions",
        lambda **kwargs: {"status": "no_open_positions", "positions_checked": 0},
    )

    result = ResearchScheduleWorker().poll_once()

    assert events == ["session_guard", "research", "dispatch"]
    assert result["attempts"][0]["quick_demo_dispatch"]["status"] == "dispatched"


@pytest.mark.parametrize(
    ("research_status", "monitor_status"),
    [
        ("partial", "completed"),
        ("failed", "completed"),
        ("completed", "feed_unavailable"),
        ("completed", "invalid_feed"),
        ("completed", None),
    ],
)
def test_worker_blocks_new_entries_unless_research_and_setup_monitor_fully_complete(
    monkeypatch, research_status, monitor_status,
):
    stub_quick_demo(monkeypatch)
    monkeypatch.setattr(
        "app.services.research_schedule_worker.get_schedules",
        lambda: [{"symbol": "EURUSD", "timeframe": "M5", "enabled": 1}],
    )
    result = {
        "status": research_status,
        "setup_monitor": (
            {"status": monitor_status, "replacement": {
                "id": "setup-unsafe", "status": "PENDING",
                "source": "mt5_bridge:headway:6475712",
            }} if monitor_status else None
        ),
    }
    monkeypatch.setattr(
        "app.services.research_schedule_worker.run_scheduled_research",
        lambda *_args, **_kwargs: result,
    )
    monkeypatch.setattr(
        worker_module, "_dispatch_quick_demo_setup",
        lambda **_kwargs: pytest.fail("Quick Demo must not receive a setup from an incomplete cycle."),
    )
    monkeypatch.setattr(
        worker_module, "_publish_long_candidate",
        lambda *args, **kwargs: pytest.fail("Long Trading must not receive a setup from an incomplete cycle."),
    )
    monkeypatch.setattr(
        "app.services.demo_position_monitor.monitor_current_demo_account_positions",
        lambda **kwargs: {"status": "no_open_positions", "positions_checked": 0},
    )

    worker = ResearchScheduleWorker()
    polled = worker.poll_once()
    attempt = polled["attempts"][0]

    assert attempt["status"] in {"partial", "failed"}
    assert attempt["quick_demo_dispatch"]["status"] == "blocked"
    assert attempt["long_trading_dispatch"]["status"] == "blocked"
    assert worker.status()["cycles_failed"] == 1


def test_worker_blocks_replacement_dispatch_when_session_guard_fails(monkeypatch):
    stub_quick_demo(monkeypatch, {
        "status": "completed",
        "sessions_considered": 1,
        "results": [{"status": "error", "session_id": "quick-1"}],
        "broker_orders_enabled": False,
    })
    monkeypatch.setattr(
        "app.services.research_schedule_worker.get_schedules",
        lambda: [{"symbol": "EURUSD", "timeframe": "M5", "enabled": 1}],
    )
    monkeypatch.setattr(
        "app.services.research_schedule_worker.run_scheduled_research",
        lambda *_args, **_kwargs: {
            "status": "completed",
            "setup_monitor": {
                "status": "completed",
                "replacement": {"id": "setup-4", "status": "PENDING"},
            },
        },
    )
    monkeypatch.setattr(
        worker_module, "_dispatch_quick_demo_setup",
        lambda **_kwargs: pytest.fail("Session management failure must block new entries."),
    )
    monkeypatch.setattr(
        "app.services.demo_position_monitor.monitor_current_demo_account_positions",
        lambda **kwargs: {"status": "no_open_positions", "positions_checked": 0},
    )

    result = ResearchScheduleWorker().poll_once()

    assert result["attempts"][0]["quick_demo_dispatch"]["status"] == "blocked"
    assert "session management failed" in result["attempts"][0]["quick_demo_dispatch"]["reason"].lower()


def test_quick_demo_dispatch_rejects_unavailable_or_mismatched_market_source(monkeypatch):
    from app.services import demo_account

    monkeypatch.setattr(
        demo_account, "get_account",
        lambda: pytest.fail("Must reject before resolving an account."),
    )
    setup = {
        "id": "setup-4", "status": "PENDING",
        "source": "mt5_bridge:headway:6475712",
    }

    unavailable = worker_module._dispatch_quick_demo_setup(setup, source=None)
    mismatch = worker_module._dispatch_quick_demo_setup(
        setup, source="mt5_bridge:exness:12345",
    )

    assert unavailable["status"] == "market_source_unavailable"
    assert mismatch["status"] == "market_source_mismatch"



def test_scheduled_research_uses_one_explicit_source_for_analysis_and_setup_refresh(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    research_scheduler.configure_schedule("XAUUSD", "M15", True, 5)
    calls = []
    monkeypatch.setattr(
        research_scheduler, "run_research_cycle",
        lambda **kwargs: calls.append(("research", kwargs)) or {"status": "completed"},
    )
    monkeypatch.setattr(
        "app.services.setup_engine.monitor_and_refresh_setups",
        lambda *args, **kwargs: calls.append(("setups", {"args": args, **kwargs}))
        or {"status": "completed"},
    )

    result = research_scheduler.run_scheduled_research(
        "XAUUSD", "M15", 300, source="mt5_bridge:headway:6475712",
    )

    assert result["status"] == "completed"
    assert calls[0][1]["source"] == "mt5_bridge:headway:6475712"
    assert calls[1][1]["source"] == "mt5_bridge:headway:6475712"



def test_worker_marks_quick_demo_stale_feed_as_failed_poll(monkeypatch):
    stub_quick_demo(monkeypatch, {
        "status": "completed",
        "sessions_considered": 1,
        "results": [{
            "status": "running",
            "session_id": "quick-2",
            "blocked_symbols": ["EURUSD"],
        }],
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
    assert "could not be fully monitored" in status["last_error"]


def test_worker_marks_unpinned_position_monitoring_as_failed_poll(monkeypatch):
    stub_quick_demo(monkeypatch)
    monkeypatch.setattr(
        "app.services.research_schedule_worker.get_schedules", lambda: [],
    )
    monkeypatch.setattr(
        "app.services.demo_position_monitor.monitor_current_demo_account_positions",
        lambda **kwargs: {
            "status": "blocked_by_market_data",
            "positions_checked": 1,
            "broker_orders_enabled": False,
        },
    )
    worker = ResearchScheduleWorker()
    worker.poll_once()
    status = worker.status()
    assert status["position_monitor_failures"] == 1
    assert status["last_successful_poll_at"] is None
    assert "fresh authenticated feed" in status["last_error"]



def test_worker_blocks_research_and_setup_state_changes_without_authenticated_source(monkeypatch):
    monkeypatch.setattr(
        "app.services.research_schedule_worker._quick_demo_market_source",
        lambda: None,
    )
    monkeypatch.setattr(
        "app.services.quick_demo_runtime.process_active_quick_demo_sessions",
        lambda *, source: {
            "status": "completed", "sessions_considered": 0,
            "results": [], "broker_orders_enabled": False,
        },
    )
    monkeypatch.setattr(
        "app.services.research_schedule_worker.get_schedules",
        lambda: [{"symbol": "EURUSD", "timeframe": "M5", "enabled": 1}],
    )
    monkeypatch.setattr(
        "app.services.research_schedule_worker.run_scheduled_research",
        lambda *_args, **_kwargs: pytest.fail(
            "Research must not read mixed or unspecified market sources."
        ),
    )
    monkeypatch.setattr(
        "app.services.demo_position_monitor.monitor_current_demo_account_positions",
        lambda **kwargs: {
            "status": "no_open_positions", "positions_checked": 0,
        },
    )

    worker = ResearchScheduleWorker()
    result = worker.poll_once()

    assert result["attempts"][0]["status"] == "blocked"
    assert "authenticated mt5 market source is unavailable" in result["attempts"][0]["reason"].lower()
    status = worker.status()
    assert status["cycles_started"] == 0
    assert status["cycles_failed"] == 1
    assert status["last_successful_poll_at"] is None
    assert "authenticated mt5 market source is unavailable" in status["last_error"].lower()


def test_worker_processes_broker_quick_sessions_and_reports_management_health(monkeypatch):
    stub_quick_demo(monkeypatch)
    calls=[]
    monkeypatch.setattr("app.services.research_schedule_worker.get_schedules",lambda:[])
    monkeypatch.setattr(
        "app.services.quick_session_ownership.process_active_quick_broker_sessions",
        lambda: calls.append("broker-quick") or {
            "status":"completed","sessions_considered":1,"sessions_completed":0,
            "results":[{"status":"closing_commands_queued","session_id":"quick-broker-1"}],
            "order_submission_enabled":False,"demo_position_management_enabled":True,
        },
    )
    monkeypatch.setattr(
        "app.services.demo_position_monitor.monitor_current_demo_account_positions",
        lambda **kwargs:{"status":"no_open_positions","positions_checked":0},
    )
    worker=ResearchScheduleWorker()
    result=worker.poll_once()
    status=worker.status()
    assert calls==["broker-quick"]
    assert result["broker_quick"]["sessions_considered"]==1
    assert status["broker_quick_cycles"]==1
    assert status["broker_quick_failures"]==0
    assert status["broker_quick_session_management_enabled"] is True
    assert status["broker_position_closure_enabled"] is True


def test_worker_marks_broker_quick_session_errors_as_failed_poll(monkeypatch):
    stub_quick_demo(monkeypatch)
    monkeypatch.setattr("app.services.research_schedule_worker.get_schedules",lambda:[])
    monkeypatch.setattr(
        "app.services.quick_session_ownership.process_active_quick_broker_sessions",
        lambda:{
            "status":"completed","sessions_considered":1,"sessions_completed":0,
            "results":[{"status":"error","session_id":"quick-broker-1"}],
        },
    )
    monkeypatch.setattr(
        "app.services.demo_position_monitor.monitor_current_demo_account_positions",
        lambda **kwargs:{"status":"no_open_positions","positions_checked":0},
    )
    worker=ResearchScheduleWorker()
    worker.poll_once()
    status=worker.status()
    assert status["broker_quick_failures"]==1
    assert status["last_successful_poll_at"] is None
    assert "broker-bound Quick sessions" in status["last_error"]

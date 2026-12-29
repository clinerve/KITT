from app.services import research_schedule_worker


def test_scheduler_status_does_not_claim_real_account_position_management():
    status = research_schedule_worker.ResearchScheduleWorker().status()
    assert status["broker_demo_position_management_enabled"] is True
    assert status["broker_live_position_management_enabled"] is False
    assert status["broker_demo_position_closure_enabled"] is True
    assert status["broker_live_position_closure_enabled"] is False
    assert status["broker_position_management_enabled"] is False


def test_scheduler_counts_blocked_quick_position_management_as_failed(monkeypatch):
    from app.services import quick_demo_runtime, quick_session_ownership, demo_position_monitor

    worker = research_schedule_worker.ResearchScheduleWorker()
    monkeypatch.setattr(research_schedule_worker, "get_schedules", lambda: [])
    monkeypatch.setattr(research_schedule_worker, "_quick_demo_market_source", lambda: "mt5_ea:headway:123456")
    monkeypatch.setattr(
        quick_demo_runtime, "process_active_quick_demo_sessions",
        lambda **kwargs: {"status": "completed", "results": []},
    )
    monkeypatch.setattr(
        quick_session_ownership, "process_active_quick_broker_sessions",
        lambda: {
            "status": "completed",
            "results": [{
                "status": "running",
                "position_exit_management": {
                    "status": "blocked",
                    "blocked_positions": [{
                        "position_identifier": "9001",
                        "reason": "VERIFIED_EXIT_COSTS_UNAVAILABLE",
                    }],
                },
            }],
        },
    )
    monkeypatch.setattr(
        research_schedule_worker, "_queue_acknowledged_long_signals",
        lambda: {"status": "completed", "queued": 0, "rejected": []},
    )
    monkeypatch.setattr(
        demo_position_monitor, "monitor_current_demo_account_positions",
        lambda **kwargs: {"status": "monitored", "positions_checked": 0},
    )

    worker.poll_once()

    status = worker.status()
    assert status["broker_quick_failures"] == 1
    assert "blocked or failed position management" in status["last_error"]

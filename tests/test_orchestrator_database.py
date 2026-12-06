
from app.services import orchestrator


def test_orchestrator_initialises_database_at_configured_path(
    tmp_path,
    monkeypatch,
):
    database = tmp_path / "storage" / "kitt.db"

    monkeypatch.setattr(
        orchestrator,
        "DB_PATH",
        database,
    )

    orchestrator.initialise_orchestrator()

    assert database.exists()

    with orchestrator._connect() as conn:
        result = conn.execute("""
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
              AND name = 'kitt_orchestration_runs'
        """).fetchone()

    assert result is not None


def test_orchestrator_connection_uses_expected_database(
    tmp_path,
    monkeypatch,
):
    database = tmp_path / "isolated-kitt.db"

    monkeypatch.setattr(
        orchestrator,
        "DB_PATH",
        database,
    )

    with orchestrator._connect() as conn:
        conn.execute("""
            CREATE TABLE connection_test (
                id INTEGER PRIMARY KEY
            )
        """)

    assert database.exists()



def test_orchestrator_honours_cancellation_at_phase_boundary(monkeypatch):
    calls = []
    monkeypatch.setattr(orchestrator, "get_market_data",
                        lambda **kwargs: calls.append("market_data") or [])
    try:
        orchestrator.run_research_cycle(
            "EURUSD", "H1", 100,
            cancel_check=lambda: True,
        )
    except orchestrator.ResearchJobCancelled:
        pass
    else:
        raise AssertionError("Expected cooperative cancellation.")
    assert calls == []


def test_orchestrator_emits_durable_phase_progress(monkeypatch):
    progress = []
    monkeypatch.setattr(orchestrator, "get_market_data", lambda **kwargs: [])
    monkeypatch.setattr(orchestrator, "inspect_candles", lambda *args: {"status": "warning"})
    monkeypatch.setattr(orchestrator, "run_market_analysis", lambda **kwargs: {})
    monkeypatch.setattr(orchestrator, "get_multi_timeframe_analysis", lambda **kwargs: {"status": "available"})
    monkeypatch.setattr(orchestrator, "get_latest_feed_status", lambda **kwargs: [])
    monkeypatch.setattr(orchestrator, "get_market_data_summary", lambda: {})
    monkeypatch.setattr(orchestrator, "_save_run", lambda **kwargs: None)
    result = orchestrator.run_research_cycle(
        "EURUSD", "H1", 100,
        progress_callback=progress.append,
    )
    completed = [item["phase"] for item in progress if item.get("completed")]
    assert completed == ["market_data", "data_quality", "market_analysis",
                         "multi_timeframe", "feed_status", "dataset_summary",
                         "evidence_assessment"]
    assert result["execution_policy"]["broker_orders_enabled"] is False


def test_orchestrator_declares_replay_only_checkpoint_policy(monkeypatch):
    monkeypatch.setattr(orchestrator, "get_market_data", lambda **kwargs: [])
    monkeypatch.setattr(orchestrator, "inspect_candles", lambda *args: {"status": "warning"})
    monkeypatch.setattr(orchestrator, "run_market_analysis", lambda **kwargs: {})
    monkeypatch.setattr(orchestrator, "get_multi_timeframe_analysis", lambda **kwargs: {"status": "available"})
    monkeypatch.setattr(orchestrator, "get_latest_feed_status", lambda **kwargs: [])
    monkeypatch.setattr(orchestrator, "get_market_data_summary", lambda: {})
    monkeypatch.setattr(orchestrator, "_save_run", lambda **kwargs: None)
    result = orchestrator.run_research_cycle("EURUSD", "H1", 100)
    assert result["recovery"]["policy"] == "replay_from_start"
    assert result["recovery"]["resumable"] is False

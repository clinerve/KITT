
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



def test_orchestrator_persists_phase_outputs_through_artifact_callback(monkeypatch):
    saved = []
    monkeypatch.setattr(orchestrator, "get_market_data", lambda **kwargs: [{"close": 1.1}])
    monkeypatch.setattr(orchestrator, "inspect_candles", lambda *args: {"status": "healthy"})
    monkeypatch.setattr(orchestrator, "run_market_analysis", lambda **kwargs: {"bias": "neutral"})
    monkeypatch.setattr(orchestrator, "get_multi_timeframe_analysis", lambda **kwargs: {"agreement": "mixed"})
    monkeypatch.setattr(orchestrator, "get_latest_feed_status", lambda **kwargs: [])
    monkeypatch.setattr(orchestrator, "get_market_data_summary", lambda: {"datasets": 1})
    monkeypatch.setattr(orchestrator, "_save_run", lambda **kwargs: None)

    def persist(phase, payload, dependency_hashes):
        saved.append((phase, payload, dependency_hashes))
        return {"payload_hash": str(len(saved)).zfill(64)}

    result = orchestrator.run_research_cycle(
        "EURUSD", "H1", 100, artifact_callback=persist,
    )
    phases = [item[0] for item in saved]
    assert phases == [
        "market_data", "data_quality", "market_analysis", "multi_timeframe",
        "feed_status", "dataset_summary", "evidence_assessment", "finalize",
    ]
    assert saved[0][1]["candles"] == [{"close": 1.1}]
    assert saved[1][2] == {"market_data": str(1).zfill(64)}
    assert result["recovery"]["artifacts_saved"] == 8
    assert result["recovery"]["resumable"] is False


def test_orchestrator_skips_downstream_artifact_when_dependency_missing(monkeypatch):
    saved = []
    monkeypatch.setattr(orchestrator, "get_market_data", lambda **kwargs: [])
    monkeypatch.setattr(orchestrator, "inspect_candles", lambda *args: {"status": "warning"})
    monkeypatch.setattr(orchestrator, "run_market_analysis", lambda **kwargs: {})
    monkeypatch.setattr(orchestrator, "get_multi_timeframe_analysis", lambda **kwargs: {"agreement": "unknown"})
    monkeypatch.setattr(orchestrator, "get_latest_feed_status", lambda **kwargs: [])
    monkeypatch.setattr(orchestrator, "get_market_data_summary", lambda: {})
    monkeypatch.setattr(orchestrator, "_save_run", lambda **kwargs: None)

    def persist(phase, payload, dependency_hashes):
        if phase == "market_data":
            raise ValueError("artifact too large")
        saved.append(phase)
        return {"payload_hash": "a" * 64}

    result = orchestrator.run_research_cycle(
        "EURUSD", "H1", 100, artifact_callback=persist,
    )
    assert saved == []
    assert result["recovery"]["artifacts_saved"] == 0
    assert any("upstream phase artifact was unavailable" in warning
               for warning in result["recovery"]["artifact_warnings"])

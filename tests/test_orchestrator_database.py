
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
                         "evidence_assessment", "finalize"]
    assert result["execution_policy"]["broker_orders_enabled"] is False


def test_orchestrator_declares_verified_artifact_reuse_policy(monkeypatch):
    monkeypatch.setattr(orchestrator, "get_market_data", lambda **kwargs: [])
    monkeypatch.setattr(orchestrator, "inspect_candles", lambda *args: {"status": "warning"})
    monkeypatch.setattr(orchestrator, "run_market_analysis", lambda **kwargs: {})
    monkeypatch.setattr(orchestrator, "get_multi_timeframe_analysis", lambda **kwargs: {"status": "available"})
    monkeypatch.setattr(orchestrator, "get_latest_feed_status", lambda **kwargs: [])
    monkeypatch.setattr(orchestrator, "get_market_data_summary", lambda: {})
    monkeypatch.setattr(orchestrator, "_save_run", lambda **kwargs: None)
    result = orchestrator.run_research_cycle("EURUSD", "H1", 100)
    assert result["recovery"]["policy"] == "verified_phase_reuse_with_replay_fallback"
    assert result["recovery"]["resumable"] is False
    assert result["recovery"]["reason"] == "no_compatible_prior_artifacts"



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



def test_orchestrator_reuses_verified_market_data_and_quality_artifacts(monkeypatch):
    calls = {"market_data": 0, "quality": 0, "loaded": []}
    monkeypatch.setattr(
        orchestrator, "get_market_data",
        lambda **kwargs: calls.update(market_data=calls["market_data"] + 1) or [],
    )
    def inspect(candles, timeframe):
        calls["quality"] += 1
        return {"status": "healthy"}
    monkeypatch.setattr(orchestrator, "inspect_candles", inspect)
    monkeypatch.setattr(orchestrator, "run_market_analysis", lambda **kwargs: {"bias": "neutral"})
    monkeypatch.setattr(orchestrator, "get_multi_timeframe_analysis", lambda **kwargs: {"agreement": "mixed"})
    monkeypatch.setattr(orchestrator, "get_latest_feed_status", lambda **kwargs: [])
    monkeypatch.setattr(orchestrator, "get_market_data_summary", lambda: {})
    monkeypatch.setattr(orchestrator, "_save_run", lambda **kwargs: None)

    market_data_hash = "c" * 64
    quality_hash = "d" * 64
    def load(phase, dependencies):
        calls["loaded"].append((phase, dependencies))
        if phase == "market_data":
            return {
                "payload_hash": market_data_hash, "verified": True, "reusable": True,
                "payload": {"candles": [{"close": 1.25}], "symbol": "EURUSD",
                            "timeframe": "H1", "source": None},
            }
        if phase == "data_quality" and dependencies == {"market_data": market_data_hash}:
            return {"payload_hash": quality_hash, "verified": True, "reusable": True,
                    "payload": {"status": "healthy"}}
        return None

    result = orchestrator.run_research_cycle(
        "EURUSD", "H1", 100, artifact_loader=load,
        artifact_callback=lambda *args: {"payload_hash": "e" * 64},
    )
    assert calls["market_data"] == 0
    assert calls["quality"] == 0
    assert ("data_quality", {"market_data": market_data_hash}) in calls["loaded"]
    assert result["recovery"]["resumable"] is True
    assert result["recovery"]["artifacts_reused"] == ["data_quality", "market_data"]
    assert result["recovery"]["artifacts_saved"] == 6



def test_orchestrator_rejects_unverified_artifact_and_recomputes(monkeypatch):
    calls = {"market_data": 0}
    monkeypatch.setattr(
        orchestrator, "get_market_data",
        lambda **kwargs: calls.update(market_data=calls["market_data"] + 1) or [],
    )
    monkeypatch.setattr(orchestrator, "inspect_candles", lambda *args: {"status": "warning"})
    monkeypatch.setattr(orchestrator, "run_market_analysis", lambda **kwargs: {})
    monkeypatch.setattr(orchestrator, "get_multi_timeframe_analysis", lambda **kwargs: {"agreement": "unknown"})
    monkeypatch.setattr(orchestrator, "get_latest_feed_status", lambda **kwargs: [])
    monkeypatch.setattr(orchestrator, "get_market_data_summary", lambda: {})
    monkeypatch.setattr(orchestrator, "_save_run", lambda **kwargs: None)

    def load(phase, dependencies):
        if phase == "market_data":
            return {
                "payload_hash": "a" * 64,
                "verified": False,
                "reusable": True,
                "payload": {"candles": [{"close": 1.2}], "symbol": "EURUSD",
                            "timeframe": "H1", "source": None},
            }
        return None

    result = orchestrator.run_research_cycle(
        "EURUSD", "H1", 100, artifact_loader=load,
    )
    assert calls["market_data"] == 1
    assert result["recovery"]["artifacts_reused"] == []
    assert any("unverified or non-reusable" in warning
               for warning in result["recovery"]["artifact_warnings"])


def test_orchestrator_rejects_non_hex_artifact_hashes(monkeypatch):
    monkeypatch.setattr(orchestrator, "get_market_data", lambda **kwargs: [])
    monkeypatch.setattr(orchestrator, "inspect_candles", lambda *args: {"status": "warning"})
    monkeypatch.setattr(orchestrator, "run_market_analysis", lambda **kwargs: {})
    monkeypatch.setattr(orchestrator, "get_multi_timeframe_analysis", lambda **kwargs: {"agreement": "unknown"})
    monkeypatch.setattr(orchestrator, "get_latest_feed_status", lambda **kwargs: [])
    monkeypatch.setattr(orchestrator, "get_market_data_summary", lambda: {})
    monkeypatch.setattr(orchestrator, "_save_run", lambda **kwargs: None)
    result = orchestrator.run_research_cycle(
        "EURUSD", "H1", 100,
        artifact_callback=lambda *args: {"payload_hash": "z" * 64},
    )
    assert result["recovery"]["artifacts_saved"] == 0
    assert any("valid hash" in warning for warning in result["recovery"]["artifact_warnings"])



def test_orchestrator_recomputes_only_malformed_downstream_artifact(monkeypatch):
    calls = {"market_data": 0, "quality": 0, "analysis": 0, "mtf": 0}
    monkeypatch.setattr(
        orchestrator, "get_market_data",
        lambda **kwargs: calls.update(market_data=calls["market_data"] + 1) or [],
    )
    monkeypatch.setattr(
        orchestrator, "inspect_candles",
        lambda *args: calls.update(quality=calls["quality"] + 1) or {"status": "warning"},
    )
    monkeypatch.setattr(
        orchestrator, "run_market_analysis",
        lambda **kwargs: calls.update(analysis=calls["analysis"] + 1) or {"bias": "neutral"},
    )
    monkeypatch.setattr(
        orchestrator, "get_multi_timeframe_analysis",
        lambda **kwargs: calls.update(mtf=calls["mtf"] + 1) or {"agreement": "mixed"},
    )
    monkeypatch.setattr(orchestrator, "get_latest_feed_status", lambda **kwargs: [])
    monkeypatch.setattr(orchestrator, "get_market_data_summary", lambda: {})
    monkeypatch.setattr(orchestrator, "_save_run", lambda **kwargs: None)

    hashes = {
        "market_data": "1" * 64,
        "data_quality": "2" * 64,
        "market_analysis": "3" * 64,
        "multi_timeframe": "4" * 64,
    }
    loaded_phases = []

    def load(phase, dependencies):
        loaded_phases.append(phase)
        payloads = {
            "market_data": {
                "candles": [{"close": 1.2}], "symbol": "EURUSD",
                "timeframe": "H1", "source": None,
            },
            "data_quality": {"status": "healthy"},
            # Cryptographically verified, but structurally incomplete.
            "market_analysis": {"status": "available"},
            "multi_timeframe": {"agreement": "mixed"},
        }
        if phase not in payloads:
            return None
        return {
            "payload_hash": hashes[phase],
            "verified": True,
            "reusable": True,
            "payload": payloads[phase],
        }

    result = orchestrator.run_research_cycle(
        "EURUSD", "H1", 100,
        artifact_loader=load,
        artifact_callback=lambda *args: {"payload_hash": "5" * 64},
    )

    assert calls == {"market_data": 0, "quality": 0, "analysis": 1, "mtf": 0}
    assert loaded_phases[:4] == [
        "market_data", "data_quality", "market_analysis", "multi_timeframe",
    ]
    assert result["recovery"]["artifacts_reused"] == [
        "data_quality", "market_data", "multi_timeframe",
    ]
    assert result["modules"]["market_analysis"] == {
        "status": "available", "result": {"bias": "neutral"},
    }
    assert any(
        "market_analysis: cached artifact payload failed phase validation" in warning
        for warning in result["recovery"]["artifact_warnings"]
    )



def test_research_cycle_pins_primary_and_multi_timeframe_candles_to_selected_source(monkeypatch):
    calls = {"market_data": [], "multi_timeframe": []}
    monkeypatch.setattr(
        orchestrator, "get_market_data",
        lambda **kwargs: calls["market_data"].append(kwargs) or [],
    )
    monkeypatch.setattr(orchestrator, "inspect_candles", lambda *_args: {"status": "warning"})
    monkeypatch.setattr(orchestrator, "run_market_analysis", lambda **_kwargs: {"bias": "neutral"})
    monkeypatch.setattr(
        orchestrator, "get_multi_timeframe_analysis",
        lambda **kwargs: calls["multi_timeframe"].append(kwargs) or {"agreement": "mixed"},
    )
    monkeypatch.setattr(orchestrator, "get_latest_feed_status", lambda **_kwargs: [])
    monkeypatch.setattr(orchestrator, "get_market_data_summary", lambda: {})
    monkeypatch.setattr(orchestrator, "_save_run", lambda **_kwargs: None)

    source = "mt5_bridge:headway:6475712"
    result = orchestrator.run_research_cycle(
        "EURUSD", "M15", 300, source=source,
    )

    assert result["status"] in {"completed", "partial"}
    assert calls["market_data"] == [{
        "symbol": "EURUSD", "timeframe": "M15", "limit": 300,
        "source": source,
    }]
    assert calls["multi_timeframe"] == [{
        "symbol": "EURUSD", "timeframes": ("H1", "H4", "D1"),
        "limit": 300, "source": source,
    }]

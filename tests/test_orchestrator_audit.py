from app.api import orchestrator_routes
from app.services import orchestrator


def test_orchestrator_run_is_bound_to_audit_receipt(monkeypatch):
    saved = {}
    audit_calls = []

    monkeypatch.setattr(orchestrator, "record_activity", lambda **kwargs: 1)
    monkeypatch.setattr(orchestrator, "get_market_data", lambda **kwargs: [])
    monkeypatch.setattr(orchestrator, "inspect_candles", lambda *args: {"status": "healthy"})
    monkeypatch.setattr(orchestrator, "run_market_analysis", lambda **kwargs: {"bias": "neutral"})
    monkeypatch.setattr(orchestrator, "get_multi_timeframe_analysis", lambda **kwargs: {"status": "available", "agreement": "mixed"})
    monkeypatch.setattr(orchestrator, "get_latest_feed_status", lambda **kwargs: [])
    monkeypatch.setattr(orchestrator, "get_market_data_summary", lambda: {})
    monkeypatch.setattr(orchestrator, "_save_run", lambda **kwargs: saved.update(kwargs))

    def append(aggregate_type, aggregate_id, event_type, details):
        audit_calls.append((aggregate_type, aggregate_id, event_type, details))
        return {"event_hash": "a" * 64, "created_at": "2026-12-10T00:00:00+00:00"}

    monkeypatch.setattr(orchestrator, "append_research_audit_event", append)

    report = orchestrator.run_research_cycle("EURUSD", "H1", 100)

    assert report["audit"]["recorded"] is True
    assert report["audit"]["event_hash"] == "a" * 64
    assert len(report["audit"]["report_sha256"]) == 64
    assert audit_calls[0][0] == "research_run"
    assert audit_calls[0][1] == report["run_id"]
    assert audit_calls[0][2] == "completed"
    assert audit_calls[0][3]["report_sha256"] == report["audit"]["report_sha256"]
    assert saved["report"]["audit"] == report["audit"]


def test_orchestrator_audit_route_returns_run_events_and_chain(monkeypatch):
    monkeypatch.setattr(orchestrator_routes, "get_research_run", lambda run_id: {"run_id": run_id})
    monkeypatch.setattr(
        orchestrator_routes,
        "list_research_audit_events",
        lambda aggregate_type, aggregate_id: {"items": [{"event_type": "completed"}], "count": 1},
    )
    monkeypatch.setattr(
        orchestrator_routes,
        "verify_research_audit_chain",
        lambda: {"valid": True, "event_count": 1, "head_hash": "a" * 64},
    )

    result = orchestrator_routes.research_run_audit("run-123")

    assert result["count"] == 1
    assert result["items"][0]["event_type"] == "completed"
    assert result["chain"]["valid"] is True


def test_orchestrator_audit_route_rejects_unknown_run(monkeypatch):
    monkeypatch.setattr(orchestrator_routes, "get_research_run", lambda run_id: None)

    try:
        orchestrator_routes.research_run_audit("missing")
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 404
    else:
        raise AssertionError("Expected a 404 for an unknown research run.")

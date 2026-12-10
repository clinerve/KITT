from app.services import health


def test_health_reports_component_failures(monkeypatch):
    monkeypatch.setattr(
        health, "get_database_health",
        lambda: {"status": "healthy", "database": "SQLite"},
    )
    monkeypatch.setattr(
        health, "get_feed_summary",
        lambda: {"failed": 1, "warning": 0, "healthy": 0,
                 "tracked_feeds": 1, "checked_at": "2026-12-06T00:00:00+00:00"},
    )
    monkeypatch.setattr(
        health, "verify_research_audit_chain",
        lambda: {"valid": True, "event_count": 0, "head_hash": None},
    )
    result = health.get_system_health()
    assert result["status"] == "unhealthy"
    assert result["components"]["market_data_feeds"]["status"] == "unhealthy"


def test_health_does_not_claim_unreported_feed_is_healthy(monkeypatch):
    monkeypatch.setattr(
        health, "get_database_health",
        lambda: {"status": "healthy", "database": "SQLite"},
    )
    monkeypatch.setattr(
        health, "get_feed_summary",
        lambda: {"failed": 0, "warning": 0, "healthy": 0,
                 "tracked_feeds": 0, "checked_at": "2026-12-06T00:00:00+00:00"},
    )
    monkeypatch.setattr(
        health, "verify_research_audit_chain",
        lambda: {"valid": True, "event_count": 0, "head_hash": None},
    )
    result = health.get_system_health()
    assert result["components"]["market_data_feeds"]["status"] == "unknown"
    assert result["status"] == "unknown"

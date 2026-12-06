
from app.api import runtime_routes


def test_runtime_health_route_returns_report(monkeypatch):
    expected = {
        "system": "KITT",
        "status": "operational_with_warnings",
        "summary": {
            "total_components": 6,
            "healthy": 4,
            "warning": 1,
            "failed": 0,
            "not_configured": 1,
        },
        "modules": {},
    }

    monkeypatch.setattr(
        runtime_routes,
        "get_runtime_report",
        lambda: expected,
    )

    result = runtime_routes.runtime_health()

    assert result == expected
    assert result["system"] == "KITT"


def test_runtime_health_route_preserves_degraded_status(monkeypatch):
    expected = {
        "system": "KITT",
        "status": "degraded",
        "summary": {
            "total_components": 6,
            "healthy": 3,
            "warning": 1,
            "failed": 2,
            "not_configured": 0,
        },
        "modules": {},
    }

    monkeypatch.setattr(
        runtime_routes,
        "get_runtime_report",
        lambda: expected,
    )

    result = runtime_routes.runtime_health()

    assert result["status"] == "degraded"
    assert result["summary"]["failed"] == 2

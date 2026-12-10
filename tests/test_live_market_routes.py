import pytest
from fastapi import HTTPException

from app.api import feed_routes


def test_live_scan_route_returns_research_only_result(monkeypatch):
    expected = {
        "status": "completed",
        "symbol": "EURUSD",
        "timeframe": "H1",
        "execution_policy": {
            "research_only": True,
            "broker_orders_enabled": False,
            "automatic_position_opening": False,
        },
    }
    monkeypatch.setattr(feed_routes, "scan_live_market", lambda **kwargs: expected)

    result = feed_routes.scan_market(
        feed_routes.FeedIngestionRequest(
            symbol="EURUSD",
            timeframe="H1",
            limit=500,
        )
    )

    assert result == expected


def test_live_scan_route_maps_invalid_request_to_bad_request(monkeypatch):
    def fail(**kwargs):
        raise ValueError("Unsupported instrument.")

    monkeypatch.setattr(feed_routes, "scan_live_market", fail)

    with pytest.raises(HTTPException) as error:
        feed_routes.scan_market(
            feed_routes.FeedIngestionRequest(
                symbol="EURUSD",
                timeframe="H1",
                limit=500,
            )
        )

    assert error.value.status_code == 400
    assert error.value.detail == "Unsupported instrument."

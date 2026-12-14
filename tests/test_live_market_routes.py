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
    monkeypatch.setattr(feed_routes, "_paired_mt5_source", lambda profile_id="default": "mt5_ea:headway:6475712")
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

    monkeypatch.setattr(feed_routes, "_paired_mt5_source", lambda profile_id="default": "mt5_ea:headway:6475712")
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



def test_live_scan_route_fails_closed_without_authenticated_pairing(monkeypatch):
    monkeypatch.setattr(feed_routes, "_paired_mt5_source", lambda profile_id="default": None)
    with pytest.raises(HTTPException) as error:
        feed_routes.scan_market(
            feed_routes.FeedIngestionRequest(
                symbol="EURUSD",
                timeframe="H1",
                limit=500,
            )
        )
    assert error.value.status_code == 409

@pytest.mark.parametrize(
    "connected, expected_override",
    [(True, False), (False, None)],
)
def test_market_session_route_uses_only_fresh_broker_session_state(
    monkeypatch, connected, expected_override,
):
    captured = {}
    bridge = {
        "connected": connected,
        "authenticated": connected,
        "account_snapshot_usable": connected,
        "positions_truncated": False,
        "broker": "HEADWAY",
        "account_id": "6475712",
        "account_trade_mode": "DEMO",
        "server": "Headway-Demo",
        "last_seen_at": "2026-12-14T15:00:00+00:00",
        "instruments": [{
            "symbol": "EURUSD",
            "trade_session_known": True,
            "trade_session_open": False,
            "quote_fresh": False,
            "quote_usable": False,
            "trade_mode": 4,
        }],
    }
    def fake_bridge_status(profile_id):
        captured["bridge_profile_id"] = profile_id
        return bridge

    monkeypatch.setattr(feed_routes, "get_bridge_status", fake_bridge_status)
    monkeypatch.setattr(
        feed_routes, "get_market_data",
        lambda **kwargs: [{"timestamp": "2026-12-14T15:00:00+00:00"}],
    )
    monkeypatch.setattr(
        feed_routes, "market_data_freshness",
        lambda *args, **kwargs: {"status": "fresh"},
    )

    def fake_session(symbol, bridge_snapshot):
        captured["session_bridge_snapshot"] = bridge_snapshot
        return {
            "symbol": symbol,
            "state": "DAILY_BREAK" if connected else "DISCONNECTED",
            "reason": "BROKER_REPORTED_CLOSED" if connected else "MT5_CONNECTION_NOT_VERIFIED",
            "existing_positions_policy": "PRESERVE_AND_RECONCILE",
        }

    monkeypatch.setattr(feed_routes, "get_market_session_from_bridge", fake_session)
    monkeypatch.setattr(feed_routes, "record_market_session_state", lambda session: {"persisted": True})
    def fake_recovery_evidence(profile_id, symbol):
        captured["recovery_profile_id"] = profile_id
        captured["recovery_symbol"] = symbol
        return {"items": [{
            "evidence": {
                "bridge_last_seen_at": "2026-12-14T15:00:00+00:00",
                "broker": "HEADWAY",
                "account_id": "6475712",
                "account_trade_mode": "DEMO",
                "server": "Headway-Demo",
                "execution_command_reconciliation": {"unresolved_count": 0},
                "quick_reconciliation_ready": True,
                "long_reconciliation_ready": True,
                "candles_fresh": True,
            }
        }]}
    monkeypatch.setattr(feed_routes, "get_market_recovery_evidence", fake_recovery_evidence)
    monkeypatch.setattr(
        feed_routes, "build_market_session_policy",
        lambda session, **kwargs: {
            "allow_new_positions": False,
            "quotes_fresh": kwargs["quotes_fresh"],
            "candles_fresh": kwargs["candles_fresh"],
        },
    )

    result = feed_routes.market_session("EURUSD", profile_id="headway-profile")

    assert captured["bridge_profile_id"] == "headway-profile"
    assert captured["recovery_profile_id"] == "headway-profile"
    assert captured["recovery_symbol"] == "EURUSD"
    assert captured["session_bridge_snapshot"] is bridge
    assert result["policy"]["quotes_fresh"] is True
    assert result["policy"]["candles_fresh"] is True
    assert result["candle_freshness"]["status"] == "fresh"

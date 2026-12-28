from app.services import quick_opportunity_pipeline as pipeline


def _bridge():
    return {
        "connected": True, "authenticated": True, "account_snapshot_usable": True,
        "positions_truncated": False, "broker": "HEADWAY",
        "account_id": "6475712", "server": "Headway-Demo",
        "instruments": [{
            "symbol": "XAUUSD", "quote_usable": True,
            "bid": 2300.0, "ask": 2300.1, "tick_time_msc": 1765380000000,
            "point": 0.01,
        }],
    }


def test_quick_pipeline_publishes_independent_quick_owned_candidate(monkeypatch):
    calls = {}
    monkeypatch.setattr(pipeline, "get_profile_broker", lambda profile: {
        "broker": "HEADWAY", "account_id": "6475712", "server_name": "Headway-Demo",
    })
    monkeypatch.setattr(pipeline, "get_bridge_status", lambda profile: _bridge())
    monkeypatch.setattr(pipeline, "get_market_session_from_bridge", lambda symbol, bridge: {
        "state": "OPEN",
    })
    candles = [{"timestamp": "2026-12-28T10:00:00+00:00"}] * 30
    monkeypatch.setattr(pipeline, "get_market_data", lambda **kwargs: candles)
    monkeypatch.setattr(pipeline, "market_data_freshness", lambda *args, **kwargs: {
        "status": "fresh",
    })
    setup = {
        "id": "quick-xauusd-buy-001", "symbol": "XAUUSD", "direction": "BUY",
        "status": "PENDING", "timeframe": "M1", "entry_price": 2300.1,
        "stop_loss": 2299.0, "target_1": 2301.5, "target_2": None,
        "target_3": None, "score": 90, "strategy_name": "QUICK_PRICE_ACTION_RETEST",
        "strategy_version": "1.0.0", "candle_timestamp": "2026-12-28T10:00:00+00:00",
        "expires_at": "2026-12-28T10:02:00+00:00",
        "source": "mt5_ea:headway:6475712",
    }
    assessment = {"decision": "approved_for_delivery", "execution_enabled": False,
                  "checks": {"zone": True}, "reward_risk": 1.27}
    monkeypatch.setattr(pipeline, "scan_quick_opportunity", lambda **kwargs: {
        "status": "candidate", "setup": setup, "risk_assessment": assessment,
    })

    def publish(profile, candidate, **kwargs):
        calls["profile"] = profile
        calls["setup"] = candidate
        calls.update(kwargs)
        return {"signal_id": "signal-quick-1", "owner_strategy": kwargs["owner_strategy"]}

    monkeypatch.setattr(pipeline, "publish_approved_signal", publish)
    result = pipeline.scan_and_publish_quick_opportunity("profile-a")

    assert result["status"] == "published"
    assert result["signal_id"] == "signal-quick-1"
    assert calls["owner_strategy"] == "QUICK"
    assert calls["setup"]["id"] == "quick-xauusd-buy-001"
    assert calls["approval_ref"].startswith("quick-price-action:")
    assert calls["setup"]["source"] == "mt5_ea:headway:6475712"


def test_quick_pipeline_holds_when_broker_market_is_closed(monkeypatch):
    monkeypatch.setattr(pipeline, "get_profile_broker", lambda profile: {
        "broker": "HEADWAY", "account_id": "6475712", "server_name": "Headway-Demo",
    })
    monkeypatch.setattr(pipeline, "get_bridge_status", lambda profile: _bridge())
    monkeypatch.setattr(pipeline, "get_market_session_from_bridge", lambda symbol, bridge: {
        "state": "DAILY_BREAK",
    })
    monkeypatch.setattr(
        pipeline, "get_market_data",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Closed market must not scan candles")),
    )
    result = pipeline.scan_and_publish_quick_opportunity("profile-a")
    assert result["status"] == "held"
    assert result["reason"] == "BROKER_MARKET_SESSION_NOT_OPEN"

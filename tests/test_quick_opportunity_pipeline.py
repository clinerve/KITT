from app.services import quick_opportunity_pipeline as pipeline


def _bridge():
    return {
        "connected": True, "authenticated": True, "account_snapshot_usable": True,
        "positions_truncated": False, "broker": "HEADWAY",
        "account_id": "6475712", "server": "Headway-Demo",
        "instruments": [{
            "symbol": "XAUUSD", "quote_usable": True,
            "bid": 3546.70, "ask": 3546.80, "tick_time_msc": 1798532514102,
            "point": 0.01,
        }],
    }


def _candles():
    return [{"timestamp": f"2026-12-29T10:{index:02d}:00+00:00"} for index in range(20)]


def test_quick_pipeline_publishes_calculated_intrabar_action(monkeypatch):
    calls = {}
    monkeypatch.setattr(pipeline, "get_profile_broker", lambda profile: {
        "broker": "HEADWAY", "account_id": "6475712", "server_name": "Headway-Demo",
    })
    monkeypatch.setattr(pipeline, "get_bridge_status", lambda profile: _bridge())
    monkeypatch.setattr(pipeline, "get_market_session_from_bridge", lambda symbol, bridge: {
        "state": "OPEN",
    })
    monkeypatch.setattr(pipeline, "get_market_data", lambda **kwargs: _candles())
    candidate_signal = {
        "id": "quick-xauusd-buy-001", "symbol": "XAUUSD", "direction": "BUY",
        "status": "PENDING", "timeframe": "M1", "entry_price": 3546.80,
        "stop_loss": 3545.80, "target_1": 3548.30, "target_2": None,
        "target_3": None, "score": 85, "strategy_name": "QUICK_INTRABAR_PRICE_ACTION",
        "strategy_version": "2.0.0", "candle_timestamp": "2026-12-29T10:00:00+00:00",
        "expires_at": "2026-12-29T10:40:15+00:00",
        "source": "mt5_ea:headway:6475712",
    }
    assessment = {
        "decision": "calculated_price_action", "execution_enabled": False,
        "checks": {"live_quote_usable": True, "intrabar_structure_triggered": True},
    }
    monkeypatch.setattr(pipeline, "scan_quick_opportunity", lambda **kwargs: {
        "status": "candidate", "signal": candidate_signal,
        "strategy_action": {"action": "BUY", "execution_timing": "INTRABAR"},
        "risk_assessment": assessment,
    })

    def publish(profile, signal, **kwargs):
        calls["profile"] = profile
        calls["signal"] = signal
        calls.update(kwargs)
        return {"signal_id": "signal-quick-1", "owner_strategy": kwargs["owner_strategy"]}

    monkeypatch.setattr(pipeline, "publish_approved_signal", publish)
    result = pipeline.scan_and_publish_quick_opportunity("profile-a")

    assert result["status"] == "published"
    assert result["signal_id"] == "signal-quick-1"
    assert result["execution_timing"] == "INTRABAR"
    assert calls["owner_strategy"] == "QUICK"
    assert calls["signal"]["id"] == "quick-xauusd-buy-001"
    assert calls["approval_ref"].startswith("quick-intrabar-action:")
    assert calls["signal"]["source"] == "mt5_ea:headway:6475712"
    assert calls["signal"]["strategy_name"] == "QUICK_INTRABAR_PRICE_ACTION"


def test_quick_pipeline_reads_m1_m5_and_m15_only_for_trend_context(monkeypatch):
    requested = []
    monkeypatch.setattr(pipeline, "get_profile_broker", lambda profile: {
        "broker": "HEADWAY", "account_id": "6475712", "server_name": "Headway-Demo",
    })
    monkeypatch.setattr(pipeline, "get_bridge_status", lambda profile: _bridge())
    monkeypatch.setattr(pipeline, "get_market_session_from_bridge", lambda symbol, bridge: {
        "state": "OPEN",
    })
    monkeypatch.setattr(pipeline, "get_market_data", lambda **kwargs: requested.append(kwargs) or _candles())
    monkeypatch.setattr(pipeline, "scan_quick_opportunity", lambda **kwargs: {
        "status": "held", "reason": "NO_PRICE_ACTION",
    })

    result = pipeline.scan_and_publish_quick_opportunity("profile-a")

    assert result["reason"] == "NO_PRICE_ACTION"
    assert {item["timeframe"] for item in requested} == {"M1", "M5", "M15"}
    assert all(item["closed_only"] is True for item in requested)
    assert all(item["source"] == "mt5_ea:headway:6475712" for item in requested)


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


def test_quick_pipeline_does_not_scan_without_current_executable_quote(monkeypatch):
    bridge = _bridge()
    bridge["instruments"][0]["quote_usable"] = False
    monkeypatch.setattr(pipeline, "get_profile_broker", lambda profile: {
        "broker": "HEADWAY", "account_id": "6475712", "server_name": "Headway-Demo",
    })
    monkeypatch.setattr(pipeline, "get_bridge_status", lambda profile: bridge)
    result = pipeline.scan_and_publish_quick_opportunity("profile-a")
    assert result["status"] == "held"
    assert result["reason"] == "FRESH_MT5_EXECUTABLE_QUOTE_REQUIRED"

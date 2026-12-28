import pytest
from pydantic import ValidationError

from app.api.live_routes import MT5CandleBatch, MT5Candle
from app.services import mt5_candle_sync


def _rows(count=30, start=1765380000, step=60):
    return [
        {
            "timestamp": start + index * step,
            "open": 1.1 + index * 0.00001,
            "high": 1.101 + index * 0.00001,
            "low": 1.099 + index * 0.00001,
            "close": 1.1005 + index * 0.00001,
            "volume": 100 + index,
        }
        for index in range(count)
    ]


def test_mt5_candle_batch_requires_ascending_unique_timestamps():
    with pytest.raises(ValidationError, match="strictly increasing"):
        MT5CandleBatch(
            symbol="EURUSD",
            timeframe="M1",
            candles=_rows(30)[:10] + _rows(30)[9:],
        )


def test_mt5_candle_rejects_non_finite_ohlc():
    row = _rows(30)[0]
    row["open"] = float("inf")
    with pytest.raises(ValidationError, match="finite"):
        MT5Candle(**row)


def test_mt5_candle_sync_imports_closed_candles(monkeypatch):
    captured = {}
    feed_events = []

    def fake_feed(**kwargs):
        feed_events.append(kwargs)

    def fake_import(**kwargs):
        captured.update(kwargs)
        return {"inserted": 30, "duplicates": 0, "revised": 0}

    monkeypatch.setattr(mt5_candle_sync, "import_market_csv", fake_import)
    monkeypatch.setattr(mt5_candle_sync, "record_feed_result", fake_feed)
    monkeypatch.setattr(mt5_candle_sync, "get_market_data", lambda **kwargs: [])
    monkeypatch.setattr(mt5_candle_sync, "monitor_current_demo_account_positions", lambda **kwargs: {"status": "no_open_positions"})
    monkeypatch.setattr(mt5_candle_sync, "process_active_quick_demo_sessions", lambda **kwargs: {"status": "completed", "sessions_considered": 0})
    monkeypatch.setattr(mt5_candle_sync, "record_unobserved_demo_positions", lambda **kwargs: {"status": "completed", "recorded": 0})
    batch = MT5CandleBatch(symbol="EURUSD", timeframe="M1", candles=_rows())
    result = mt5_candle_sync.sync_mt5_candle_batches("HEADWAY", "123456", [batch])

    assert result["accepted_batches"] == 1
    assert result["rejected_batches"] == 0
    assert captured["symbol"] == "EURUSD"
    assert captured["timeframe"] == "M1"
    assert captured["source"] == "mt5_ea:headway:123456"
    assert "is_closed" in captured["content"]
    assert ",True" in captured["content"]
    assert feed_events[0]["provider"] == "mt5_ea"
    assert feed_events[0]["status"] in {"healthy", "warning"}
    assert feed_events[0]["symbol"] == "EURUSD"


def test_mt5_candle_sync_rejects_future_timestamps(monkeypatch):
    called = False
    feed_events = []

    def fake_feed(**kwargs):
        feed_events.append(kwargs)

    def fake_import(**kwargs):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(mt5_candle_sync, "import_market_csv", fake_import)
    monkeypatch.setattr(mt5_candle_sync, "record_feed_result", fake_feed)
    future = _rows(30, start=2_000_000_000)
    batch = MT5CandleBatch(symbol="XAUUSD", timeframe="M5", candles=future)
    result = mt5_candle_sync.sync_mt5_candle_batches("EXNESS", "987654", [batch])

    assert result["rejected_batches"] == 1
    assert result["results"][0]["status"] == "rejected"
    assert called is False
    assert feed_events[0]["status"] == "failed"
    diagnostics = result["results"][0]["timestamp_diagnostics"]
    assert diagnostics["future_timestamp_count"] == 30
    assert diagnostics["future_tolerance_seconds"] == 60
    assert diagnostics["maximum_future_seconds"] > 0
    assert feed_events[0]["details"]["timestamp_diagnostics"] == diagnostics


def test_mt5_candle_sync_rejects_bad_batch_without_stopping_other_batches(monkeypatch):
    imported = []

    def fake_import(**kwargs):
        imported.append(kwargs["symbol"])
        return {"inserted": len(imported)}

    monkeypatch.setattr(mt5_candle_sync, "import_market_csv", fake_import)
    monkeypatch.setattr(mt5_candle_sync, "get_market_data", lambda **kwargs: [])
    monkeypatch.setattr(mt5_candle_sync, "monitor_current_demo_account_positions", lambda **kwargs: {"status": "no_open_positions"})
    monkeypatch.setattr(mt5_candle_sync, "process_active_quick_demo_sessions", lambda **kwargs: {"status": "completed", "sessions_considered": 0})
    monkeypatch.setattr(mt5_candle_sync, "record_unobserved_demo_positions", lambda **kwargs: {"status": "completed", "recorded": 0})
    valid = MT5CandleBatch(symbol="EURUSD", timeframe="M1", candles=_rows())
    bad_rows = _rows(start=2_000_000_000)
    bad = MT5CandleBatch(symbol="XAUUSD", timeframe="M1", candles=bad_rows)
    result = mt5_candle_sync.sync_mt5_candle_batches("HEADWAY", "123456", [valid, bad])

    assert result["accepted_batches"] == 1
    assert result["rejected_batches"] == 1
    assert imported == ["EURUSD"]



def test_mt5_candle_sync_triggers_source_pinned_research_after_history_threshold(monkeypatch):
    monkeypatch.setattr(mt5_candle_sync, "get_market_session_from_bridge", lambda symbol, bridge_snapshot: {
        "symbol": symbol, "state": "OPEN", "reason": "TEST_SESSION_OPEN",
        "existing_positions_policy": "NORMAL_RISK_MANAGEMENT",
    })
    monkeypatch.setattr(mt5_candle_sync, "record_market_session_state", lambda session: {"persisted": True})
    captured = {}
    monkeypatch.setattr(mt5_candle_sync, "process_active_quick_demo_sessions", lambda **kwargs: {"status": "completed", "sessions_considered": 0})
    monkeypatch.setattr(mt5_candle_sync, "import_market_csv", lambda **kwargs: {"inserted": 100, "duplicates": 0, "revised": 0})
    monkeypatch.setattr(mt5_candle_sync, "record_feed_result", lambda **kwargs: None)
    monkeypatch.setattr(mt5_candle_sync, "get_market_data", lambda **kwargs: [{}] * 100)
    monkeypatch.setattr(mt5_candle_sync, "market_data_freshness", lambda *args, **kwargs: {"status": "fresh"})

    def fake_scan(**kwargs):
        captured.update(kwargs)
        return {"status": "completed", "scan": {"scan_id": "scan-1"}}

    monkeypatch.setattr(mt5_candle_sync, "scan_live_market", fake_scan)
    dispatched = []
    dispatch_context = {}
    def capture_dispatch(setup, **kwargs):
        dispatched.append(setup)
        dispatch_context.update(kwargs)
        return {"status": "permission_disabled"}
    monkeypatch.setattr(
        mt5_candle_sync, "dispatch_research_setup_to_demo_if_enabled",
        capture_dispatch,
    )
    def completed_scan(**kwargs):
        captured.update(kwargs)
        return {"status": "completed", "scan": {"scan_id": "scan-1"},
                "setup": {"id": "setup-1", "status": "PENDING"}}
    monkeypatch.setattr(mt5_candle_sync, "scan_live_market", completed_scan)
    batch = MT5CandleBatch(symbol="XAUUSD", timeframe="M15", candles=_rows(100, step=900))
    result = mt5_candle_sync.sync_mt5_candle_batches("EXNESS", "998877", [batch])

    assert captured["symbol"] == "XAUUSD"
    assert captured["timeframe"] == "M15"
    assert captured["source"] == "mt5_ea:exness:998877"
    assert result["results"][0]["research_scan"]["scan"]["scan_id"] == "scan-1"
    assert dispatched == [{"id": "setup-1", "status": "PENDING"}]
    assert dispatch_context == {"source": "mt5_ea:exness:998877"}
    assert result["results"][0]["research_scan"]["demo_dispatch"]["status"] == "permission_disabled"



def test_quick_session_management_runs_before_same_cycle_setup_dispatch(monkeypatch):
    monkeypatch.setattr(mt5_candle_sync, "get_market_session_from_bridge", lambda symbol, bridge_snapshot: {
        "symbol": symbol, "state": "OPEN", "reason": "TEST_SESSION_OPEN",
        "existing_positions_policy": "NORMAL_RISK_MANAGEMENT",
    })
    monkeypatch.setattr(mt5_candle_sync, "record_market_session_state", lambda session: {"persisted": True})
    events = []
    monkeypatch.setattr(mt5_candle_sync, "import_market_csv", lambda **kwargs: {"inserted": 100})
    monkeypatch.setattr(mt5_candle_sync, "record_feed_result", lambda **kwargs: None)
    monkeypatch.setattr(mt5_candle_sync, "get_market_data", lambda **kwargs: [{}] * 100)
    monkeypatch.setattr(mt5_candle_sync, "market_data_freshness", lambda *args, **kwargs: {"status": "fresh"})
    monkeypatch.setattr(
        mt5_candle_sync, "monitor_current_demo_account_positions",
        lambda **kwargs: events.append("monitor") or {"status": "monitored"},
    )
    monkeypatch.setattr(
        mt5_candle_sync, "process_active_quick_demo_sessions",
        lambda **kwargs: events.append("quick_sessions") or {"status": "completed"},
    )
    monkeypatch.setattr(
        mt5_candle_sync, "record_unobserved_demo_positions",
        lambda **kwargs: events.append("learning") or {"status": "completed"},
    )
    monkeypatch.setattr(
        mt5_candle_sync, "scan_live_market",
        lambda **kwargs: events.append("scan") or {
            "status": "completed", "setup": {"id": "setup-1", "status": "PENDING"},
        },
    )
    monkeypatch.setattr(
        mt5_candle_sync, "dispatch_research_setup_to_demo_if_enabled",
        lambda setup, **kwargs: events.append("dispatch") or {"status": "permission_disabled"},
    )

    batch = MT5CandleBatch(symbol="EURUSD", timeframe="M1", candles=_rows(100))
    result = mt5_candle_sync.sync_mt5_candle_batches("HEADWAY", "123456", [batch])

    assert events == ["monitor", "learning", "quick_sessions", "scan", "dispatch"]
    assert result["results"][0]["demo_runtime"]["quick_sessions"]["status"] == "completed"



def test_authenticated_profile_scan_flows_into_mql5_signal_gate(monkeypatch):
    from app.live import signal_delivery

    captured = {}
    monkeypatch.setattr(mt5_candle_sync, "get_market_session_from_bridge", lambda symbol, bridge_snapshot: {
        "symbol": symbol, "state": "OPEN", "reason": "TEST_SESSION_OPEN",
        "existing_positions_policy": "NORMAL_RISK_MANAGEMENT",
    })
    monkeypatch.setattr(mt5_candle_sync, "record_market_session_state", lambda session: {"persisted": True})
    monkeypatch.setattr(mt5_candle_sync, "get_bridge_status", lambda profile_id: {
        "connected": True, "authenticated": True, "account_snapshot_usable": True,
        "positions_truncated": False,
        "instruments": [{"symbol": "EURUSD", "quote_fresh": True, "quote_usable": True}],
    })
    monkeypatch.setattr(mt5_candle_sync, "import_market_csv", lambda **kwargs: {"inserted": 100})
    monkeypatch.setattr(mt5_candle_sync, "record_feed_result", lambda **kwargs: None)
    monkeypatch.setattr(mt5_candle_sync, "get_market_data", lambda **kwargs: [{}] * 100)
    monkeypatch.setattr(mt5_candle_sync, "market_data_freshness", lambda *args, **kwargs: {"status": "fresh"})
    monkeypatch.setattr(mt5_candle_sync, "process_active_quick_demo_sessions", lambda **kwargs: {"status": "completed"})
    monkeypatch.setattr(
        mt5_candle_sync, "scan_live_market",
        lambda **kwargs: {
            "status": "completed",
            "setup": {"id": "setup-1", "status": "PENDING"},
            "setup_context": {"status": "context_aligned"},
        },
    )
    monkeypatch.setattr(
        mt5_candle_sync, "dispatch_research_setup_to_demo_if_enabled",
        lambda *args, **kwargs: {"status": "permission_disabled"},
    )
    monkeypatch.setattr(
        "app.services.long_trading_ownership.read_long_trading_activation",
        lambda profile_id: {"enabled": False},
    )

    def fake_publish(profile_id, scan, **kwargs):
        captured["profile_id"] = profile_id
        captured["scan"] = scan
        captured["owner_strategy"] = kwargs.get("owner_strategy")
        return {"status": "published", "signal_id": "signal-1"}

    monkeypatch.setattr(signal_delivery, "publish_research_scan_if_eligible", fake_publish)
    batch = MT5CandleBatch(symbol="EURUSD", timeframe="M15", candles=_rows(100, step=900))
    result = mt5_candle_sync.sync_mt5_candle_batches(
        "HEADWAY", "123456", [batch], profile_id="profile-a",
    )

    assert captured == {}
    delivery = result["results"][0]["research_scan"]["mql5_signal_delivery"]
    assert delivery["status"] == "held_long_activation_disabled"
    assert "Long-owned" in delivery["reason"]


def test_authenticated_profile_scan_routes_signal_to_long_when_long_mode_is_active(monkeypatch):
    from app.live import signal_delivery

    captured = {}
    monkeypatch.setattr(mt5_candle_sync, "get_market_session_from_bridge", lambda symbol, bridge_snapshot: {
        "symbol": symbol, "state": "OPEN", "reason": "TEST_SESSION_OPEN",
        "existing_positions_policy": "NORMAL_RISK_MANAGEMENT",
    })
    monkeypatch.setattr(mt5_candle_sync, "record_market_session_state", lambda session: {"persisted": True})
    monkeypatch.setattr(mt5_candle_sync, "get_bridge_status", lambda profile_id: {
        "connected": True, "authenticated": True, "account_snapshot_usable": True,
        "positions_truncated": False,
        "instruments": [{"symbol": "EURUSD", "quote_fresh": True, "quote_usable": True}],
    })
    monkeypatch.setattr(mt5_candle_sync, "import_market_csv", lambda **kwargs: {"inserted": 100})
    monkeypatch.setattr(mt5_candle_sync, "record_feed_result", lambda **kwargs: None)
    monkeypatch.setattr(mt5_candle_sync, "get_market_data", lambda **kwargs: [{}] * 100)
    monkeypatch.setattr(mt5_candle_sync, "market_data_freshness", lambda *args, **kwargs: {"status": "fresh"})
    monkeypatch.setattr(mt5_candle_sync, "process_active_quick_demo_sessions", lambda **kwargs: {"status": "completed"})
    monkeypatch.setattr(
        mt5_candle_sync, "scan_live_market",
        lambda **kwargs: {
            "status": "completed",
            "setup": {"id": "setup-long", "status": "PENDING"},
            "setup_context": {"status": "context_aligned"},
        },
    )
    monkeypatch.setattr(
        mt5_candle_sync, "dispatch_research_setup_to_demo_if_enabled",
        lambda *args, **kwargs: {"status": "permission_disabled"},
    )
    monkeypatch.setattr(
        "app.services.long_trading_ownership.read_long_trading_activation",
        lambda profile_id: {"enabled": True, "account_mode": "DEMO"},
    )

    def fake_publish(profile_id, scan, **kwargs):
        captured["profile_id"] = profile_id
        captured["owner_strategy"] = kwargs.get("owner_strategy")
        captured["scan"] = scan
        return {"status": "published", "signal_id": "long-signal"}

    monkeypatch.setattr(signal_delivery, "publish_research_scan_if_eligible", fake_publish)
    batch = MT5CandleBatch(symbol="EURUSD", timeframe="M15", candles=_rows(100, step=900))
    result = mt5_candle_sync.sync_mt5_candle_batches(
        "HEADWAY", "123456", [batch], profile_id="profile-a",
    )

    assert captured["profile_id"] == "profile-a"
    assert captured["owner_strategy"] == "LONG"
    assert result["results"][0]["research_scan"]["mql5_signal_delivery"]["signal_id"] == "long-signal"


def test_authenticated_profile_scan_preserves_quick_owner_when_long_is_inactive(monkeypatch):
    from app.live import signal_delivery

    captured = {}
    monkeypatch.setattr(mt5_candle_sync, "get_market_session_from_bridge", lambda symbol, bridge_snapshot: {
        "symbol": symbol, "state": "OPEN", "reason": "TEST_SESSION_OPEN",
        "existing_positions_policy": "NORMAL_RISK_MANAGEMENT",
    })
    monkeypatch.setattr(mt5_candle_sync, "record_market_session_state", lambda session: {"persisted": True})
    monkeypatch.setattr(mt5_candle_sync, "get_bridge_status", lambda profile_id: {
        "connected": True, "authenticated": True, "account_snapshot_usable": True,
        "positions_truncated": False,
        "instruments": [{"symbol": "EURUSD", "quote_fresh": True, "quote_usable": True}],
    })
    monkeypatch.setattr(mt5_candle_sync, "import_market_csv", lambda **kwargs: {"inserted": 100})
    monkeypatch.setattr(mt5_candle_sync, "record_feed_result", lambda **kwargs: None)
    monkeypatch.setattr(mt5_candle_sync, "get_market_data", lambda **kwargs: [{}] * 100)
    monkeypatch.setattr(mt5_candle_sync, "market_data_freshness", lambda *args, **kwargs: {"status": "fresh"})
    monkeypatch.setattr(mt5_candle_sync, "process_active_quick_demo_sessions", lambda **kwargs: {"status": "completed"})
    monkeypatch.setattr(
        mt5_candle_sync, "scan_live_market",
        lambda **kwargs: {
            "status": "completed",
            "setup": {"id": "setup-quick", "status": "PENDING"},
            "setup_context": {"status": "context_aligned"},
        },
    )
    monkeypatch.setattr(
        mt5_candle_sync, "dispatch_research_setup_to_demo_if_enabled",
        lambda *args, **kwargs: {"status": "permission_disabled"},
    )
    monkeypatch.setattr(
        "app.services.long_trading_ownership.read_long_trading_activation",
        lambda profile_id: {"enabled": False},
    )

    def fake_publish(profile_id, scan, **kwargs):
        captured["owner_strategy"] = kwargs.get("owner_strategy")
        return {"status": "published", "signal_id": "quick-signal"}

    monkeypatch.setattr(signal_delivery, "publish_research_scan_if_eligible", fake_publish)
    batch = MT5CandleBatch(symbol="EURUSD", timeframe="M15", candles=_rows(100, step=900))
    result = mt5_candle_sync.sync_mt5_candle_batches(
        "HEADWAY", "123456", [batch], profile_id="profile-a",
    )

    assert captured == {}
    delivery = result["results"][0]["research_scan"]["mql5_signal_delivery"]
    assert delivery["status"] == "held_long_activation_disabled"
    assert "Long-owned" in delivery["reason"]


def test_authenticated_profile_scan_does_not_publish_with_stale_candles(monkeypatch):
    from app.live import signal_delivery

    published = []
    monkeypatch.setattr(mt5_candle_sync, "get_market_session_from_bridge", lambda symbol, bridge_snapshot: {
        "symbol": symbol, "state": "OPEN", "reason": "TEST_SESSION_OPEN",
        "existing_positions_policy": "NORMAL_RISK_MANAGEMENT",
    })
    monkeypatch.setattr(mt5_candle_sync, "record_market_session_state", lambda session: {"persisted": True})
    monkeypatch.setattr(mt5_candle_sync, "get_bridge_status", lambda profile_id: {
        "connected": True, "authenticated": True, "account_snapshot_usable": True,
        "positions_truncated": False,
        "instruments": [{"symbol": "EURUSD", "quote_fresh": True, "quote_usable": True}],
    })
    monkeypatch.setattr(mt5_candle_sync, "import_market_csv", lambda **kwargs: {"inserted": 100})
    monkeypatch.setattr(mt5_candle_sync, "record_feed_result", lambda **kwargs: None)
    monkeypatch.setattr(
        mt5_candle_sync, "market_data_freshness",
        lambda *args, **kwargs: {"status": "stale_feed", "reason": "CANDLE_TOO_OLD"},
    )
    monkeypatch.setattr(mt5_candle_sync, "process_active_quick_demo_sessions", lambda **kwargs: {"status": "completed"})
    monkeypatch.setattr(
        mt5_candle_sync, "get_market_data",
        lambda **kwargs: pytest.fail("stale candles must not be loaded for a live scan"),
    )
    monkeypatch.setattr(
        mt5_candle_sync, "scan_live_market",
        lambda **kwargs: pytest.fail("stale candles must never start a live research scan"),
    )
    monkeypatch.setattr(
        signal_delivery, "publish_research_scan_if_eligible",
        lambda *args, **kwargs: published.append(True) or {"status": "published"},
    )

    batch = MT5CandleBatch(symbol="EURUSD", timeframe="M15", candles=_rows(100, step=900))
    result = mt5_candle_sync.sync_mt5_candle_batches(
        "HEADWAY", "123456", [batch], profile_id="profile-stale-candles",
    )

    assert published == []
    scan = result["results"][0]["research_scan"]
    assert scan["status"] == "held_stale_market_batch"
    assert scan["candle_freshness"]["reason"] == "CANDLE_TOO_OLD"
    assert scan["live_scan_started"] is False


def test_stale_mt5_batch_is_imported_for_audit_but_never_triggers_live_scan(monkeypatch):
    feed_events = []
    monkeypatch.setattr(
        mt5_candle_sync, "import_market_csv",
        lambda **kwargs: {"inserted": 0, "duplicates": 30, "revised": 0},
    )
    monkeypatch.setattr(
        mt5_candle_sync, "record_feed_result",
        lambda **kwargs: feed_events.append(kwargs),
    )
    monkeypatch.setattr(mt5_candle_sync, "get_market_data", lambda **kwargs: pytest.fail("stale batch must not read research history"))
    monkeypatch.setattr(mt5_candle_sync, "market_data_freshness", lambda *args, **kwargs: {
        "status": "stale", "reason": "CANDLE_TOO_OLD",
    })
    monkeypatch.setattr(
        mt5_candle_sync, "monitor_current_demo_account_positions",
        lambda **kwargs: {"status": "no_open_positions"},
    )
    monkeypatch.setattr(
        mt5_candle_sync, "record_unobserved_demo_positions",
        lambda **kwargs: {"status": "completed", "recorded": 0},
    )
    monkeypatch.setattr(
        mt5_candle_sync, "process_active_quick_demo_sessions",
        lambda **kwargs: {"status": "completed", "sessions_considered": 0},
    )
    monkeypatch.setattr(
        mt5_candle_sync, "scan_live_market",
        lambda **kwargs: pytest.fail("stale batch must not start a live scan"),
    )

    batch = MT5CandleBatch(symbol="EURUSD", timeframe="M1", candles=_rows())
    result = mt5_candle_sync.sync_mt5_candle_batches("HEADWAY", "demo-account", [batch])

    assert result["accepted_batches"] == 1
    assert result["results"][0]["research_scan"]["status"] == "held_stale_market_batch"
    assert result["results"][0]["research_scan"]["live_scan_started"] is False
    # Historical candle integrity remains healthy; recency is reported
    # separately and still blocks live research while the bar is stale.
    assert result["results"][0]["quality"]["status"] == "healthy"
    assert feed_events[0]["status"] == "healthy"
    assert feed_events[0]["details"]["freshness"]["status"] == "stale"
    assert feed_events[0]["details"]["quality"]["staleness_checked"] is False

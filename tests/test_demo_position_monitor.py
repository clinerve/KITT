import pytest

from app.services import demo_position_monitor as monitor


def test_current_account_monitor_skips_when_no_active_demo_account(monkeypatch):
    from app.services import demo_account
    monkeypatch.setattr(demo_account, "get_account", lambda: None)
    result = monitor.monitor_current_demo_account_positions()
    assert result["status"] == "no_active_demo_account"
    assert result["broker_orders_enabled"] is False


def test_current_account_monitor_uses_only_fresh_m1_closes(monkeypatch):
    from app.services import demo_account, market_data, setup_engine

    monkeypatch.setattr(demo_account, "get_account", lambda: {
        "id": "demo-1", "enabled": 1
    })
    monkeypatch.setattr(monitor, "list_demo_positions", lambda *_args: [
        {"id": "p1", "symbol": "EURUSD"},
        {"id": "p2", "symbol": "XAUUSD"},
    ])
    observed_sources = []
    monkeypatch.setattr(market_data, "get_market_data", lambda symbol, timeframe, limit, source=None: (
        observed_sources.append(source) or [
            {"timestamp": "2026-12-10T10:00:00+00:00", "close": 1.105 if symbol == "EURUSD" else 2650.5}
        ]
    ))
    monkeypatch.setattr(setup_engine, "market_data_freshness", lambda timestamp, timeframe: {
        "status": "fresh" if timestamp.startswith("2026-12-10T10:00") else "stale_feed"
    })
    captured = {}
    monkeypatch.setattr(monitor, "monitor_account_positions", lambda account_id, prices:
        captured.update({"account_id": account_id, "prices": prices}) or {
            "account_id": account_id, "positions_checked": 2, "results": []
        })

    result = monitor.monitor_current_demo_account_positions(source="mt5_bridge:headway:123")
    assert observed_sources == ["mt5_bridge:headway:123", "mt5_bridge:headway:123"]
    assert captured["account_id"] == "demo-1"
    assert captured["prices"] == {"EURUSD": 1.105, "XAUUSD": 2650.5}
    assert result["status"] == "monitored"
    assert result["price_basis"] == "FRESH_STORED_M1_CANDLE_CLOSE"
    assert result["broker_orders_enabled"] is False


def test_current_account_monitor_blocks_stale_feed(monkeypatch):
    from app.services import demo_account, market_data, setup_engine

    monkeypatch.setattr(demo_account, "get_account", lambda: {
        "id": "demo-2", "enabled": 1
    })
    monkeypatch.setattr(monitor, "list_demo_positions", lambda *_args: [
        {"id": "p3", "symbol": "EURUSD"},
    ])
    monkeypatch.setattr(market_data, "get_market_data", lambda *_args, **_kwargs: [
        {"timestamp": "2026-12-01T00:00:00+00:00", "close": 1.1}
    ])
    monkeypatch.setattr(setup_engine, "market_data_freshness", lambda *_args: {
        "status": "stale_feed", "age_seconds": 999999
    })
    captured = {}
    monkeypatch.setattr(monitor, "monitor_account_positions", lambda account_id, prices:
        captured.update(prices) or {
            "account_id": account_id, "positions_checked": 1, "results": []
        })

    result = monitor.monitor_current_demo_account_positions()
    assert captured == {}
    assert result["status"] == "blocked_by_market_data"
    assert result["feeds"]["EURUSD"]["status"] == "stale_feed"



def test_current_account_monitor_settles_manage_only_session_when_already_flat(monkeypatch):
    from app.services import demo_account, auto_bot

    monkeypatch.setattr(demo_account, "get_account", lambda: {
        "id": "demo-manage-only", "enabled": 1
    })
    monkeypatch.setattr(monitor, "list_demo_positions", lambda *_args: [])
    captured = {}
    monkeypatch.setattr(auto_bot, "evaluate_auto_bot_account_session", lambda account_id:
        captured.update({"account_id": account_id}) or {
            "id": "session-1", "state": "COMPLETED",
            "stop_reason": "SESSION_PROFIT_TARGET_REACHED",
        })

    result = monitor.monitor_current_demo_account_positions()

    assert result["status"] == "no_open_positions"
    assert result["auto_bot_session"]["state"] == "COMPLETED"
    assert captured["account_id"] == "demo-manage-only"
    assert result["broker_orders_enabled"] is False

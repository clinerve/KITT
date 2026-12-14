from contextlib import contextmanager
from datetime import datetime

from app.services import research_schedule_worker as worker


def test_long_candidate_uses_context_gate_and_publishes_only_when_active(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        "app.services.long_trading_ownership.read_long_trading_activation",
        lambda profile_id: {"enabled": True, "account_mode": "DEMO"},
    )
    monkeypatch.setattr(
        "app.services.market_data.get_market_data",
        lambda *args, **kwargs: [{"timestamp": str(i), "open": 1, "high": 2, "low": 0.5, "close": 1.5} for i in range(120)],
    )
    monkeypatch.setattr(
        "app.services.live_price_action.analyse_live_price_action",
        lambda candles, latest_bar_closed_verified: {"status": "ready", "structure": {"direction": "bullish"}},
    )
    monkeypatch.setattr(
        "app.services.setup_context_assessment.assess_setup_context",
        lambda setup, research, price_action: captured.update({
            "research": research, "price_action": price_action,
        }) or {"status": "context_aligned"},
    )
    monkeypatch.setattr(
        "app.live.signal_delivery.publish_research_scan_if_eligible",
        lambda profile_id, scan, **kwargs: captured.update({"scan": scan, "owner_strategy": kwargs.get("owner_strategy")}) or {
            "status": "published", "signal_id": "signal-1",
        },
    )
    setup = {"id": "setup-1", "symbol": "EURUSD", "timeframe": "H1", "status": "PENDING"}
    report = {
        "modules": {
            "market_analysis": {
                "status": "available",
                "result": {
                    "status": "analyzed",
                    "trend": {"classification": "bullish"},
                    "market_structure": {"direction": "bullish"},
                },
            },
            "multi_timeframe": {"agreement": "bullish"},
        },
    }
    result = worker._publish_long_candidate(
        setup, source="mt5_ea:headway:demo-1", research_result=report,
    )
    assert result["status"] == "published"
    assert captured["research"]["evidence_inputs"]["primary_trend"] == "bullish"
    assert captured["scan"]["setup_context"]["status"] == "context_aligned"
    assert captured["owner_strategy"] == "LONG"


def test_long_candidate_does_not_publish_when_long_mode_is_inactive(monkeypatch):
    monkeypatch.setattr(
        "app.services.long_trading_ownership.read_long_trading_activation",
        lambda profile_id: {"enabled": False, "reason": "Long Trading is off."},
    )
    monkeypatch.setattr(
        "app.live.signal_delivery.publish_research_scan_if_eligible",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not publish")),
    )
    result = worker._publish_long_candidate(
        {"id": "setup-1", "status": "PENDING"},
        source="mt5_bridge:headway:demo-1",
        research_result={"modules": {}},
    )
    assert result["status"] == "inactive"
    assert result["reason"] == "Long Trading is off."


def test_scheduler_queues_only_acknowledged_signals_without_existing_commands(monkeypatch):
    class Rows:
        def fetchall(self):
            return [{"signal_id": "signal-1"}, {"signal_id": "signal-2"}]

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, query, params):
            assert "s.state='ACKNOWLEDGED'" in query
            assert "s.owner_strategy='LONG'" in query
            assert "s.expires_at>?" in query
            assert "c.command_id IS NULL" in query
            assert params[0] == "default"
            assert len(params) == 2
            assert datetime.fromisoformat(params[1]).tzinfo is not None
            return Rows()

    monkeypatch.setattr(
        "app.db.database.get_connection", lambda: Connection(),
    )
    monkeypatch.setattr(
        "app.services.long_trading_ownership.read_long_trading_activation",
        lambda profile_id: {"enabled": True, "account_mode": "DEMO"},
    )
    queued = []
    monkeypatch.setattr(
        "app.live.execution_commands.queue_long_trading_entry",
        lambda profile_id, signal_id: queued.append(signal_id) or {
            "command_id": "cmd-" + signal_id,
        },
    )
    result = worker._queue_acknowledged_long_signals()
    assert result["queued"] == 2
    assert queued == ["signal-1", "signal-2"]
    assert result["order_submission_enabled"] is True


def test_selected_market_source_uses_mql5_ea_provider_after_legacy_agent_retirement(monkeypatch):
    from app.services import research_schedule_worker as worker

    monkeypatch.setattr(
        "app.live.accounts.get_profile_broker",
        lambda profile_id: {
            "broker": "HEADWAY", "account_id": "demo-1",
            "server_name": "Headway-Demo",
        },
    )
    monkeypatch.setattr(
        "app.live.bridge.get_bridge_status",
        lambda profile_id: {
            "connected": True, "authenticated": True,
            "broker": "HEADWAY", "account_id": "demo-1",
            "server": "Headway-Demo",
        },
    )

    assert worker._quick_demo_market_source() == "mt5_ea:headway:demo-1"


def test_selected_market_source_rejects_mismatched_terminal_identity(monkeypatch):
    from app.services import research_schedule_worker as worker

    monkeypatch.setattr(
        "app.live.accounts.get_profile_broker",
        lambda profile_id: {
            "broker": "HEADWAY", "account_id": "demo-1",
            "server_name": "Headway-Demo",
        },
    )
    monkeypatch.setattr(
        "app.live.bridge.get_bridge_status",
        lambda profile_id: {
            "connected": True, "authenticated": True,
            "broker": "HEADWAY", "account_id": "other-account",
        },
    )

    assert worker._quick_demo_market_source() is None


def test_selected_market_source_rejects_server_mismatch(monkeypatch):
    from app.services import research_schedule_worker as worker

    monkeypatch.setattr(
        "app.live.accounts.get_profile_broker",
        lambda profile_id: {
            "broker": "HEADWAY", "account_id": "demo-1",
            "server_name": "Headway-Demo",
        },
    )
    monkeypatch.setattr(
        "app.live.bridge.get_bridge_status",
        lambda profile_id: {
            "connected": True, "authenticated": True,
            "broker": "HEADWAY", "account_id": "demo-1",
            "server": "Headway-Live",
        },
    )

    assert worker._quick_demo_market_source() is None


def test_selected_market_source_rejects_missing_server_identity(monkeypatch):
    from app.services import research_schedule_worker as worker

    monkeypatch.setattr(
        "app.live.accounts.get_profile_broker",
        lambda profile_id: {
            "broker": "HEADWAY", "account_id": "demo-1",
            "server_name": "",
        },
    )
    monkeypatch.setattr(
        "app.live.bridge.get_bridge_status",
        lambda profile_id: {
            "connected": True, "authenticated": True,
            "broker": "HEADWAY", "account_id": "demo-1",
            "server": "Headway-Demo",
        },
    )

    assert worker._quick_demo_market_source() is None

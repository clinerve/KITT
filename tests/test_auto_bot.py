import pytest

import app.services.auto_bot as auto_bot


@pytest.fixture
def isolated_auto_bot_db(tmp_path, monkeypatch):
    monkeypatch.setattr(auto_bot, "DB_PATH", tmp_path / "kitt.db")
    auto_bot.initialise_auto_bot()


def test_auto_bot_defaults_to_disabled_monitor_only(isolated_auto_bot_db):
    config = auto_bot.get_auto_bot_config()
    assert config["enabled"] is False
    assert config["mode"] == "MONITOR_ONLY"


def test_auto_bot_rejects_non_monitor_only_mode(isolated_auto_bot_db):
    with pytest.raises(ValueError, match="MONITOR_ONLY"):
        auto_bot.update_auto_bot_config({"mode": "AUTONOMOUS_DEMO"})


def test_auto_bot_rejects_invalid_section(isolated_auto_bot_db):
    with pytest.raises(ValueError, match="section"):
        auto_bot.update_auto_bot_config({"section": "UNSAFE"})


def test_auto_bot_session_start_and_stop(isolated_auto_bot_db):
    started = auto_bot.start_session("QUICK_TRADING")
    assert started is not None
    assert started["status"] == "RUNNING"
    assert auto_bot.get_auto_bot_config()["enabled"] is True

    auto_bot.stop_session("test complete")
    assert auto_bot.get_active_session() is None
    assert auto_bot.get_auto_bot_config()["enabled"] is False


def test_disabled_cycle_does_not_run_research(isolated_auto_bot_db, monkeypatch):
    def unexpected_research(**kwargs):
        raise AssertionError("Research must not run while disabled.")

    monkeypatch.setattr(auto_bot, "run_research_cycle", unexpected_research)
    result = auto_bot.run_auto_bot_cycle()
    assert result["status"] == "disabled"
    assert result["reports"] == []



def test_portfolio_cycle_reports_missing_virtual_account(isolated_auto_bot_db, monkeypatch):
    auto_bot.update_auto_bot_config({
        "enabled": True,
        "section": "PORTFOLIO",
    })
    monkeypatch.setattr(auto_bot, "get_account", lambda: None)
    result = auto_bot.run_auto_bot_cycle()
    assert result["status"] == "partial"
    assert result["reports"][0]["portfolio_status"] == "unavailable"



def test_quick_cycle_ingests_fresh_data_before_research(isolated_auto_bot_db, monkeypatch):
    auto_bot.update_auto_bot_config({
        "enabled": True,
        "section": "QUICK_TRADING",
        "symbols": ["EURUSD"],
    })
    calls = {"research": 0}

    monkeypatch.setattr(
        auto_bot,
        "ingest_market_data",
        lambda **kwargs: {
            "status": "healthy",
            "latest_timestamp": "2026-12-10T10:00:00+00:00",
        },
    )

    def research(**kwargs):
        calls["research"] += 1
        return {"status": "completed", "module_count": 7, "error_count": 0}

    monkeypatch.setattr(auto_bot, "run_research_cycle", research)
    monkeypatch.setattr(
        auto_bot,
        "get_strategy_analysis",
        lambda **kwargs: {
            "status": "ready",
            "strategy": "KITT EMA-RSI Research Strategy",
            "version": "1.0.0",
            "signal": "bullish_watch",
            "timestamp": "2026-12-10T10:00:00+00:00",
            "metrics": {"atr_percent": 0.4},
            "reasons": ["Research conditions met."],
            "execution_enabled": False,
        },
    )
    result = auto_bot.run_auto_bot_cycle()

    assert result["status"] == "completed"
    assert calls["research"] == 1
    assert result["reports"][0]["feed_status"] == "healthy"
    decision = result["reports"][0]["strategy_decision"]
    assert decision["signal"] == "bullish_watch"
    assert decision["decision"] == "research_only"
    assert decision["risk_gate"] == "not_authorised_for_execution"
    assert result["reports"][0]["execution_policy"]["paper_orders_created"] == 0


def test_unhealthy_feed_blocks_research(isolated_auto_bot_db, monkeypatch):
    auto_bot.update_auto_bot_config({
        "enabled": True,
        "section": "QUICK_TRADING",
        "symbols": ["EURUSD"],
    })

    monkeypatch.setattr(
        auto_bot,
        "ingest_market_data",
        lambda **kwargs: {"status": "warning"},
    )

    def unexpected_research(**kwargs):
        raise AssertionError("Research must be withheld on unhealthy data.")

    monkeypatch.setattr(auto_bot, "run_research_cycle", unexpected_research)
    result = auto_bot.run_auto_bot_cycle()

    assert result["status"] == "partial"
    assert result["reports"][0]["research_status"] == "skipped"

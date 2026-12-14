import pytest

from app.services.setup_engine import build_setup


def candles_with_rising_trend(*, breakout: bool):
    candles = []
    for index in range(100):
        close = 1.0 + index * 0.0001
        if index == 99 and breakout:
            close += 0.01
        candles.append({
            "timestamp": f"2026-12-10T10:{index:02d}:00+00:00",
            "open": close - 0.0001,
            "high": close + 0.0004,
            "low": close - 0.0004,
            "close": close,
            "source": "unit-test",
        })
    return candles


def test_setup_requires_confirmed_breakout_and_quality_threshold():
    result = build_setup("EURUSD", "M5", candles_with_rising_trend(breakout=True))
    assert result["direction"] == "BUY"
    assert result["score"] >= 75
    assert result["status"] == "PENDING"
    assert result["entry_price"] is not None


def test_setup_is_withheld_without_confirmed_breakout():
    result = build_setup("EURUSD", "M5", candles_with_rising_trend(breakout=False))
    assert result["direction"] == "BUY"
    assert result["status"] == "WAIT"
    assert result["entry_price"] is None
    assert any("not confirmed a breakout" in reason for reason in result["reasoning"])


def test_unqualified_candidate_is_not_persisted_as_a_setup():
    from app.services.setup_engine import persist_setup

    result = persist_setup({
        "symbol": "EURUSD",
        "timeframe": "M5",
        "direction": "BUY",
        "status": "WAIT",
        "entry_price": None,
        "stop_loss": None,
        "target_1": None,
        "reasoning": ["Breakout not confirmed."],
    })

    assert result["status"] == "NO_SETUP"
    assert result["id"] is None
    assert result["published"] is False


def test_setup_requires_minimum_historical_candle_count():
    with pytest.raises(ValueError, match="At least 100 candles"):
        build_setup("EURUSD", "M5", candles_with_rising_trend(breakout=True)[:99])



def test_setup_invalidation_uses_directional_stop_crossing():
    from app.services.setup_engine import setup_is_invalidated

    buy = {"direction": "BUY", "stop_loss": 1.09}
    sell = {"direction": "SELL", "stop_loss": 1.11}

    assert setup_is_invalidated(buy, 1.089)
    assert not setup_is_invalidated(buy, 1.091)
    assert setup_is_invalidated(sell, 1.111)
    assert not setup_is_invalidated(sell, 1.109)
    assert not setup_is_invalidated({"direction": "WAIT", "stop_loss": 1.1}, 1.2)


def test_market_data_freshness_rejects_stale_open_session_data():
    from datetime import datetime, timezone
    from app.services.setup_engine import market_data_freshness

    now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    result = market_data_freshness("2026-12-10T10:00:00Z", "M5", now)
    assert result["status"] == "stale_feed"


def test_market_data_freshness_does_not_treat_weekend_closure_as_bad_feed():
    from datetime import datetime, timezone
    from app.services.setup_engine import market_data_freshness

    # Saturday afternoon in New York: the standard FX session is closed.
    now = datetime(2026, 12, 12, 18, 0, tzinfo=timezone.utc)
    result = market_data_freshness("2026-12-11T21:00:00Z", "M5", now)
    assert result["status"] == "market_closed"


def test_market_data_freshness_rejects_future_and_malformed_timestamps():
    from datetime import datetime, timezone
    from app.services.setup_engine import market_data_freshness

    now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    assert market_data_freshness("not-a-time", "H1", now)["status"] == "invalid_timestamp"
    assert market_data_freshness("2026-12-10T13:00:00Z", "H1", now)["status"] == "future_timestamp"



def test_monitor_preserves_setups_when_feed_is_stale(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from app.services import setup_engine

    stale = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
    monkeypatch.setattr(
        setup_engine, "get_market_data",
        lambda *args, **kwargs: [{"timestamp": stale, "close": 1.08}],
    )
    monkeypatch.setattr(setup_engine, "is_forex_session_open", lambda now=None: True)
    monkeypatch.setattr(
        setup_engine, "market_data_freshness",
        lambda *args, **kwargs: {"status": "stale_feed", "age_seconds": 10800},
    )
    transitions = []
    monkeypatch.setattr(
        "app.services.setup_lifecycle.list_setups",
        lambda **kwargs: [{"setup_id": "old-1", "symbol": "EURUSD",
                           "timeframe": "M5", "status": "ACTIVE",
                           "setup": {"direction": "BUY", "stop_loss": 1.09}}],
    )
    monkeypatch.setattr(
        "app.services.setup_lifecycle.transition_setup",
        lambda *args, **kwargs: transitions.append(args),
    )
    result = setup_engine.monitor_and_refresh_setups("EURUSD", "M5")

    assert result["status"] == "stale_feed"
    assert result["invalidated"] == []
    assert result["replacement"] is None
    assert transitions == []


def test_monitor_invalidates_breached_setup_and_searches_for_replacement(monkeypatch):
    from datetime import datetime, timezone
    from app.services import setup_engine

    fresh = datetime.now(timezone.utc).isoformat()
    transitions = []
    market_calls = []
    monkeypatch.setattr(
        setup_engine, "get_market_data",
        lambda *args, **kwargs: market_calls.append((args, kwargs))
        or [{"timestamp": fresh, "close": 1.08}],
    )
    monkeypatch.setattr(
        "app.services.setup_lifecycle.list_setups",
        lambda **kwargs: [{"setup_id": "old-1", "symbol": "EURUSD",
                           "timeframe": "M5", "status": "ACTIVE",
                           "setup": {"direction": "BUY", "stop_loss": 1.09}}],
    )
    monkeypatch.setattr(
        "app.services.setup_lifecycle.transition_setup",
        lambda *args, **kwargs: transitions.append(args),
    )
    generation_calls = []
    monkeypatch.setattr(
        setup_engine, "generate_setup",
        lambda *args, **kwargs: generation_calls.append((args, kwargs))
        or {"id": "new-2", "status": "PENDING"},
    )

    result = setup_engine.monitor_and_refresh_setups("EURUSD", "M5")

    assert result["status"] == "completed"
    assert result["invalidated"] == ["old-1"]
    assert result["replacement"]["id"] == "new-2"
    assert result["replacement_is_new"] is True
    assert transitions[0][0] == "old-1"
    assert transitions[0][1] == "INVALIDATED"
    assert market_calls[0][1]["closed_only"] is True
    assert generation_calls[0][1]["closed_only"] is True


def test_trade_plan_requires_multi_strategy_and_higher_timeframe_confluence():
    from app.services.setup_engine import apply_strategy_confluence

    setup = {
        "direction": "BUY",
        "status": "PENDING",
        "score": 90,
        "structure_confirmation": True,
        "entry_price": 1.1000,
        "stop_loss": 1.0980,
        "target_1": 1.1020,
        "target_2": 1.1040,
        "target_3": 1.1060,
        "risk_reward_1": 1.0,
        "risk_reward_2": 2.0,
        "risk_reward_3": 3.0,
        "atr": 0.0010,
        "rsi": 60.0,
        "ema_fast": 1.1010,
        "ema_slow": 1.1000,
        "reasoning": [],
    }
    result = apply_strategy_confluence(
        setup,
        {"H1": "BUY", "H4": "BUY", "D1": "BUY"},
    )
    assert result["status"] == "PENDING"
    assert result["entry_price"] == 1.1000
    assert result["context_agreement"]["status"] == "AGREED"
    assert all(value == "PASS" for value in result["strategy_checks"].values())


def test_trade_plan_is_withheld_when_higher_timeframes_conflict():
    from app.services.setup_engine import apply_strategy_confluence

    setup = {
        "direction": "BUY",
        "status": "PENDING",
        "score": 90,
        "structure_confirmation": True,
        "entry_price": 1.1000,
        "stop_loss": 1.0980,
        "target_1": 1.1020,
        "target_2": 1.1040,
        "target_3": 1.1060,
        "risk_reward_1": 1.0,
        "risk_reward_2": 2.0,
        "risk_reward_3": 3.0,
        "atr": 0.0010,
        "rsi": 60.0,
        "ema_fast": 1.1010,
        "ema_slow": 1.1000,
        "reasoning": [],
    }
    result = apply_strategy_confluence(
        setup,
        {"H1": "BUY", "H4": "SELL", "D1": "BUY"},
    )
    assert result["status"] == "WAIT"
    assert result["entry_price"] is None
    assert result["stop_loss"] is None
    assert result["target_1"] is None
    assert result["context_agreement"]["status"] == "NOT_CONFIRMED"


def test_trade_plan_is_withheld_when_context_is_unavailable():
    from app.services.setup_engine import apply_strategy_confluence

    setup = {
        "direction": "SELL",
        "status": "PENDING",
        "score": 90,
        "structure_confirmation": True,
        "entry_price": 1.1000,
        "stop_loss": 1.1020,
        "target_1": 1.0980,
        "target_2": 1.0960,
        "target_3": 1.0940,
        "risk_reward_1": 1.0,
        "risk_reward_2": 2.0,
        "risk_reward_3": 3.0,
        "atr": 0.0010,
        "rsi": 40.0,
        "ema_fast": 1.0990,
        "ema_slow": 1.1000,
        "reasoning": [],
    }
    result = apply_strategy_confluence(
        setup,
        {"H1": "UNAVAILABLE", "H4": "NEUTRAL", "D1": "UNAVAILABLE"},
    )
    assert result["status"] == "WAIT"
    assert result["entry_price"] is None
    assert result["context_agreement"]["aligned"] == 0

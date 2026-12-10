from __future__ import annotations

import sqlite3

import pytest

from app.services import auto_bot


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(auto_bot, "DATABASE_PATH", tmp_path / "kitt-test.db")
    auto_bot.initialise_auto_bot_schema()
    return auto_bot.DATABASE_PATH


def seed_session(db_path, *, mode="QUICK", target=25.0, state="RUNNING"):
    with sqlite3.connect(db_path) as db:
        db.execute("""
            INSERT INTO kitt_auto_bot_sessions (
                id, account_id, environment, mode, symbol, timeframe,
                target_profit, starting_equity, state, config_json,
                created_at, updated_at
            ) VALUES (
                'session-1', 'demo-1', 'DEMO', ?, 'EURUSD', 'M1',
                ?, 1000, ?, '{"max_session_loss": 50}', '2026-12-10T00:00:00+00:00',
                '2026-12-10T00:00:00+00:00'
            )
        """, (mode, target, state))


def test_quick_profit_target_latches_manage_only_until_positions_close(isolated_db):
    seed_session(isolated_db)

    reached = auto_bot.evaluate_session_state(
        "session-1", current_equity=1025.50, open_positions=2
    )
    assert reached["state"] == "MANAGE_ONLY"
    assert reached["can_open_new_positions"] is False
    assert reached["management_only"] is True
    assert reached["stop_reason"] == "SESSION_PROFIT_TARGET_REACHED"

    retraced = auto_bot.evaluate_session_state(
        "session-1", current_equity=1012.00, open_positions=1
    )
    assert retraced["state"] == "MANAGE_ONLY"
    assert retraced["can_open_new_positions"] is False

    completed = auto_bot.evaluate_session_state(
        "session-1", current_equity=1010.00, open_positions=0
    )
    assert completed["state"] == "COMPLETED"
    assert completed["can_open_new_positions"] is False


def test_quick_target_with_no_open_positions_completes_immediately(isolated_db):
    seed_session(isolated_db)
    result = auto_bot.evaluate_session_state(
        "session-1", current_equity=1025.00, open_positions=0
    )
    assert result["state"] == "COMPLETED"
    assert result["target_reached_at"] is not None


def test_session_loss_limit_stops_entries_and_waits_for_positions(isolated_db):
    seed_session(isolated_db)
    result = auto_bot.evaluate_session_state(
        "session-1", current_equity=949.00, open_positions=1
    )
    assert result["state"] == "STOPPING"
    assert result["can_open_new_positions"] is False

    settled = auto_bot.evaluate_session_state(
        "session-1", current_equity=949.00, open_positions=0
    )
    assert settled["state"] == "STOPPED"


def test_position_mode_does_not_apply_quick_profit_target(isolated_db):
    seed_session(isolated_db, mode="POSITION", target=None)
    result = auto_bot.evaluate_session_state(
        "session-1", current_equity=1200.00, open_positions=1
    )
    assert result["state"] == "RUNNING"
    assert result["can_open_new_positions"] is True


def test_stalled_small_loss_requires_no_favourable_progress():
    result = auto_bot.evaluate_stalled_trade(
        closed_candles_since_entry=5,
        max_favourable_excursion_r=0.04,
        current_loss_r=0.18,
    )
    assert result["close_recommended"] is True
    assert result["execution_authorized"] is False


@pytest.mark.parametrize(
    "candles,mfe,loss",
    [
        (4, 0.01, 0.10),
        (8, 0.20, 0.10),
        (8, 0.01, 0.40),
        (8, 0.01, 0.00),
    ],
)
def test_stalled_exit_does_not_trigger_outside_policy(candles, mfe, loss):
    result = auto_bot.evaluate_stalled_trade(
        closed_candles_since_entry=candles,
        max_favourable_excursion_r=mfe,
        current_loss_r=loss,
    )
    assert result["close_recommended"] is False


def test_active_session_gate_is_fail_closed():
    assert auto_bot.should_open_new_position(None) is False
    assert auto_bot.should_open_new_position({
        "environment": "LIVE", "state": "RUNNING",
        "can_open_new_positions": True,
    }) is False
    assert auto_bot.should_open_new_position({
        "environment": "DEMO", "state": "MANAGE_ONLY",
        "can_open_new_positions": False,
    }) is False
    assert auto_bot.should_open_new_position({
        "environment": "DEMO", "state": "RUNNING",
        "can_open_new_positions": True,
    }) is True


def test_invalid_session_inputs_are_rejected(isolated_db):
    seed_session(isolated_db)
    with pytest.raises(ValueError):
        auto_bot.evaluate_session_state(
            "session-1", current_equity=float("nan"), open_positions=0
        )
    with pytest.raises(ValueError):
        auto_bot.evaluate_session_state(
            "session-1", current_equity=1000, open_positions=-1
        )



def test_auto_bot_dispatch_rejects_manage_only_session():
    result = auto_bot.dispatch_auto_bot_setup(
        {"id": "setup-1", "symbol": "EURUSD"},
        {"id": "session-1", "account_id": "demo-1", "environment": "DEMO",
         "state": "MANAGE_ONLY", "can_open_new_positions": False},
    )
    assert result["status"] == "entry_blocked"
    assert result["broker_orders_enabled"] is False


def test_auto_bot_dispatch_enforces_symbol_and_timeframe(monkeypatch):
    result = auto_bot.dispatch_auto_bot_setup(
        {"id": "setup-1", "symbol": "XAUUSD", "timeframe": "M1"},
        {"id": "session-1", "account_id": "demo-1", "environment": "DEMO",
         "state": "RUNNING", "can_open_new_positions": True, "symbol": "EURUSD",
         "timeframe": "M1", "config": {}},
    )
    assert result["status"] == "symbol_mismatch"


def test_auto_bot_dispatch_enforces_concurrency_limit(monkeypatch):
    from app.services import demo_account

    monkeypatch.setattr(
        demo_account, "list_demo_positions",
        lambda account_id, status: [{"symbol": "EURUSD", "id": "position-1"}],
    )
    result = auto_bot.dispatch_auto_bot_setup(
        {"id": "setup-1", "symbol": "EURUSD", "timeframe": "M1"},
        {"id": "session-1", "account_id": "demo-1", "environment": "DEMO",
         "state": "RUNNING", "can_open_new_positions": True, "symbol": "EURUSD",
         "timeframe": "M1", "config": {"max_open_positions": 1}},
    )
    assert result["status"] == "position_limit_reached"

from datetime import datetime, timedelta, timezone

import pytest

from app.services import quick_trading


@pytest.fixture
def session_db(tmp_path, monkeypatch):
    from app.db import database
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "quick.db")
    quick_trading.initialise_quick_session_schema()


def test_session_captures_per_session_profit_trailing_preference(session_db):
    disabled = quick_trading.start_quick_session("demo-off", 10)
    enabled = quick_trading.start_quick_session(
        "demo-on", 1000, profit_trailing_enabled=True,
    )
    assert disabled["profit_trailing_enabled"] is False
    assert enabled["profit_trailing_enabled"] is True
    assert quick_trading.get_quick_session(enabled["id"])["profit_trailing_enabled"] is True
    assert enabled["session_duration_seconds"] == 300


@pytest.mark.parametrize("value", [0, 1, "true", None])
def test_session_rejects_non_boolean_profit_trailing_preference(session_db, value):
    with pytest.raises(ValueError, match="boolean"):
        quick_trading.start_quick_session(
            "demo", 10, profit_trailing_enabled=value,
        )


def test_session_locks_starting_equity_and_derives_fixed_position_tiers(session_db):
    session = quick_trading.start_quick_session(
        "demo", 1000, equity_reference=20.0,
    )
    assert session["equity_reference"] == pytest.approx(20.0)
    assert session["position_profit_targets"] == {
        "A": pytest.approx(3.0),
        "B": pytest.approx(5.0),
        "C": pytest.approx(10.0),
        "D": pytest.approx(20.0),
    }
    updated = quick_trading.evaluate_quick_session(
        session["id"], realised_pnl=50, floating_pnl=0,
    )
    assert updated["equity_reference"] == pytest.approx(20.0)
    assert updated["position_profit_targets"]["C"] == pytest.approx(10.0)


@pytest.mark.parametrize("equity", [0, -1, float("nan"), float("inf"), True])
def test_session_rejects_invalid_starting_equity_reference(session_db, equity):
    with pytest.raises(ValueError, match="Equity reference"):
        quick_trading.start_quick_session(
            "demo", 100, equity_reference=equity,
        )


def test_session_target_range_and_hard_deadline(session_db):
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="between"):
        quick_trading.start_quick_session("demo", 9, now=now)
    session = quick_trading.start_quick_session("demo", 10, now=now)
    assert session["status"] == "RUNNING"
    assert datetime.fromisoformat(session["deadline_at"]) - now == timedelta(minutes=1)
    assert session["profit_target"] == 10


@pytest.mark.parametrize(
    ("target", "expected_seconds"),
    [
        (10, 60),
        (1000, 300),
        (10000, 900),
        (50000, 3600),
        (500000, 3600),
    ],
)
def test_session_duration_scales_with_profit_target(session_db, target, expected_seconds):
    session = quick_trading.start_quick_session("demo", target)
    started = datetime.fromisoformat(session["started_at"])
    deadline = datetime.fromisoformat(session["deadline_at"])
    assert (deadline - started).total_seconds() == expected_seconds
    assert session["session_duration_seconds"] == expected_seconds


def test_one_active_session_per_account(session_db):
    quick_trading.start_quick_session("demo", 50)
    with pytest.raises(ValueError, match="already has an active"):
        quick_trading.start_quick_session("demo", 100)


def test_net_target_includes_realised_floating_and_costs(session_db):
    session = quick_trading.start_quick_session("demo", 100)
    updated = quick_trading.evaluate_quick_session(
        session["id"], realised_pnl=60, floating_pnl=50, costs=10
    )
    assert updated["net_session_pnl"] == 100
    assert updated["status"] == "CLOSING"
    assert updated["close_reason"] == "PROFIT_TARGET_REACHED"


def test_floating_loss_reduces_session_profit(session_db):
    session = quick_trading.start_quick_session("demo", 100)
    updated = quick_trading.evaluate_quick_session(
        session["id"], realised_pnl=80, floating_pnl=-30, costs=5
    )
    assert updated["net_session_pnl"] == 45
    assert updated["status"] == "RUNNING"


def test_deadline_stops_session_without_target(session_db):
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    session = quick_trading.start_quick_session("demo", 10, now=now)
    updated = quick_trading.evaluate_quick_session(
        session["id"], realised_pnl=0, floating_pnl=0, now=now + timedelta(minutes=30)
    )
    assert updated["status"] == "CLOSING"
    assert updated["close_reason"] == "MAXIMUM_DURATION_REACHED"


def test_completion_requires_confirmed_flat_session(session_db):
    session = quick_trading.start_quick_session("demo", 10)
    quick_trading.evaluate_quick_session(session["id"], realised_pnl=10, floating_pnl=0)
    with pytest.raises(ValueError, match="remains open"):
        quick_trading.complete_quick_session(session["id"], all_session_positions_closed=False)
    assert quick_trading.complete_quick_session(
        session["id"], all_session_positions_closed=True
    )["status"] == "COMPLETED"


def test_completed_session_is_immutable(session_db):
    session = quick_trading.start_quick_session("demo", 10)
    quick_trading.evaluate_quick_session(session["id"], realised_pnl=10, floating_pnl=0)
    quick_trading.complete_quick_session(session["id"], all_session_positions_closed=True)
    unchanged = quick_trading.evaluate_quick_session(
        session["id"], realised_pnl=999, floating_pnl=999
    )
    assert unchanged["status"] == "COMPLETED"
    assert unchanged["net_session_pnl"] == 10


def test_dynamic_volume_respects_risk_margin_and_step():
    result = quick_trading.calculate_dynamic_volume(
        equity=10000, free_margin=500, risk_budget_percent=0.05,
        loss_per_lot=100, margin_per_lot=200,
        volume_min=0.01, volume_max=10, volume_step=0.01,
    )
    assert result["approved"] is True
    assert result["volume"] == 0.05
    assert result["estimated_risk"] == 5
    assert result["estimated_margin"] == 10


def test_dynamic_volume_capacity_scales_with_equity():
    small = quick_trading.calculate_dynamic_volume(
        equity=5000, free_margin=10000, risk_budget_percent=0.1,
        loss_per_lot=100, margin_per_lot=100,
        volume_min=0.01, volume_max=10, volume_step=0.01,
    )
    larger = quick_trading.calculate_dynamic_volume(
        equity=10000, free_margin=10000, risk_budget_percent=0.1,
        loss_per_lot=100, margin_per_lot=100,
        volume_min=0.01, volume_max=10, volume_step=0.01,
    )
    assert small["approved"] is True
    assert larger["approved"] is True
    assert small["volume"] == 0.05
    assert larger["volume"] == 0.10


def test_dynamic_volume_rejects_exhausted_risk():
    result = quick_trading.calculate_dynamic_volume(
        equity=10000, free_margin=500, risk_budget_percent=1,
        loss_per_lot=100, margin_per_lot=200,
        volume_min=0.01, volume_max=10, volume_step=0.01, existing_risk=100,
    )
    assert result["approved"] is False
    assert result["volume"] == 0


@pytest.mark.parametrize("overrides", [
    {"equity": float("nan")}, {"risk_budget_percent": 0},
    {"loss_per_lot": 0}, {"volume_step": 0},
])
def test_dynamic_volume_rejects_invalid_metadata(overrides):
    values = dict(
        equity=10000, free_margin=500, risk_budget_percent=1,
        loss_per_lot=100, margin_per_lot=200,
        volume_min=0.01, volume_max=10, volume_step=0.01,
    )
    values.update(overrides)
    with pytest.raises(ValueError):
        quick_trading.calculate_dynamic_volume(**values)



@pytest.mark.parametrize("invalid", [None, "not-a-number", float("inf"), float("-inf")])
def test_dynamic_volume_rejects_non_numeric_and_non_finite_values(invalid):
    values = dict(
        equity=10000, free_margin=500, risk_budget_percent=1,
        loss_per_lot=100, margin_per_lot=200,
        volume_min=0.01, volume_max=10, volume_step=0.01,
    )
    values["equity"] = invalid
    with pytest.raises(ValueError, match="finite number"):
        quick_trading.calculate_dynamic_volume(**values)


def test_dynamic_volume_normalises_numeric_inputs():
    result = quick_trading.calculate_dynamic_volume(
        equity="10000", free_margin="500", risk_budget_percent="0.05",
        loss_per_lot="100", margin_per_lot="200",
        volume_min="0.01", volume_max="10", volume_step="0.01",
    )
    assert result["approved"] is True
    assert result["volume"] == 0.05


def test_session_rejects_naive_timestamp(session_db):
    with pytest.raises(ValueError, match="timezone"):
        quick_trading.start_quick_session(
            "demo", 10, now=datetime(2026, 12, 11, 12, 0)
        )


def test_session_rejects_negative_costs(session_db):
    session = quick_trading.start_quick_session("demo", 10)
    with pytest.raises(ValueError, match="Costs cannot be negative"):
        quick_trading.evaluate_quick_session(
            session["id"], realised_pnl=0, floating_pnl=0, costs=-1
        )



@pytest.mark.parametrize(
    ("instrument", "entry", "stop", "expected_loss", "expected_margin"),
    [
        ({
            "symbol": "XAUUSD",
            "trade_tick_size": 0.01,
            "trade_tick_value_loss": 1.0,
            "contract_size": 100,
            "margin_per_lot_buy": 230.0,
            "margin_per_lot_sell": 230.0,
            "currency_profit": "USD",
            "currency_margin": "USD",
            "volume_min": 0.01,
            "volume_max": 100,
            "volume_step": 0.01,
        }, 2300.0, 2295.0, 500.0, 230.0),
        ({
            "symbol": "EURUSD",
            "trade_tick_size": 0.00001,
            "trade_tick_value_loss": 1.0,
            "contract_size": 100000,
            "margin_per_lot_buy": 108.0,
            "margin_per_lot_sell": 108.0,
            "currency_profit": "USD",
            "currency_margin": "EUR",
            "volume_min": 0.01,
            "volume_max": 100,
            "volume_step": 0.01,
        }, 1.08, 1.079, 100.0, 108.0),
    ],
)
def test_broker_sizing_inputs_use_symbol_tick_and_contract_metadata(
    instrument, entry, stop, expected_loss, expected_margin
):
    result = quick_trading.derive_broker_sizing_inputs(
        entry_price=entry,
        stop_loss=stop,
        direction="BUY",
        leverage=1000,
        account_currency="USD",
        instrument=instrument,
    )
    assert result["loss_per_lot"] == pytest.approx(expected_loss)
    assert result["margin_per_lot"] == pytest.approx(expected_margin)


def test_broker_sizing_rejects_missing_contract_metadata():
    with pytest.raises(ValueError, match="trade_tick_value_loss"):
        quick_trading.derive_broker_sizing_inputs(
            entry_price=2300,
            stop_loss=2295,
            direction="BUY",
            leverage=1000,
            account_currency="USD",
            instrument={
                "symbol": "XAUUSD",
                "trade_tick_size": 0.01,
                "volume_min": 0.01,
                "volume_max": 100,
                "volume_step": 0.01,
                "currency_profit": "USD",
                "currency_margin": "USD",
            },
        )


def test_broker_sizing_rejects_currency_mismatch():
    with pytest.raises(ValueError, match="USD account and profit currencies"):
        quick_trading.derive_broker_sizing_inputs(
            entry_price=1.08,
            stop_loss=1.079,
            direction="BUY",
            leverage=1000,
            account_currency="EUR",
            instrument={
                "symbol": "EURUSD",
                "trade_tick_size": 0.00001,
                "trade_tick_value_loss": 1.0,
                "contract_size": 100000,
                "currency_profit": "USD",
                "currency_margin": "EUR",
                "volume_min": 0.01,
                "volume_max": 100,
                "volume_step": 0.01,
            },
        )



def test_quick_trade_volume_combines_broker_metadata_and_risk_limits():
    result = quick_trading.calculate_quick_trade_volume(
        equity=15000,
        free_margin=10000,
        risk_budget_percent=0.1,
        entry_price=2300,
        stop_loss=2295,
        direction="BUY",
        leverage=1000,
        account_currency="USD",
        instrument={
            "symbol": "XAUUSD",
            "trade_tick_size": 0.01,
            "trade_tick_value_loss": 1.0,
            "contract_size": 100,
            "margin_per_lot_buy": 230.0,
            "margin_per_lot_sell": 230.0,
            "currency_profit": "USD",
            "currency_margin": "USD",
            "volume_min": 0.01,
            "volume_max": 100,
            "volume_step": 0.01,
        },
    )
    assert result["sizing"]["approved"] is True
    assert result["sizing"]["volume"] == 0.03
    assert result["sizing"]["estimated_risk"] == pytest.approx(15.0)
    assert result["sizing"]["estimated_margin"] == pytest.approx(6.9)



def test_dynamic_volume_never_exceeds_broker_max_or_step():
    result = quick_trading.calculate_dynamic_volume(
        equity=10000,
        free_margin=10000,
        risk_budget_percent=0.1,
        loss_per_lot=333.3333333,
        margin_per_lot=100,
        volume_min=0.01,
        volume_max=0.025,
        volume_step=0.01,
    )
    assert result["approved"] is True
    assert result["volume"] == 0.02
    assert result["volume"] <= 0.025
    assert round(result["volume"] / 0.01, 8).is_integer()
    assert result["estimated_risk"] <= result["risk_cap"]



def test_broker_sizing_rounds_risk_distance_up_to_whole_ticks():
    result = quick_trading.derive_broker_sizing_inputs(
        entry_price=2300.0,
        stop_loss=2295.994,
        direction="BUY",
        leverage=1000,
        account_currency="USD",
        instrument={
            "symbol": "XAUUSD",
            "trade_tick_size": 0.01,
            "trade_tick_value_loss": 1.0,
            "contract_size": 100,
            "margin_per_lot_buy": 230.0,
            "margin_per_lot_sell": 231.0,
            "currency_profit": "USD",
            "currency_margin": "USD",
            "volume_min": 0.01,
            "volume_max": 100,
            "volume_step": 0.01,
        },
    )
    assert result["risk_ticks"] == 401
    assert result["risk_distance_price"] == pytest.approx(4.01)
    assert result["loss_per_lot"] == pytest.approx(401.0)


@pytest.mark.parametrize(
    ("direction", "stop"),
    [("BUY", 2300.0), ("BUY", 2301.0), ("SELL", 2300.0), ("SELL", 2299.0)],
)
def test_broker_sizing_rejects_stop_on_wrong_side(direction, stop):
    with pytest.raises(ValueError, match="stop loss must be"):
        quick_trading.derive_broker_sizing_inputs(
            entry_price=2300.0,
            stop_loss=stop,
            direction=direction,
            leverage=1000,
            account_currency="USD",
            instrument={
                "symbol": "XAUUSD",
                "trade_tick_size": 0.01,
                "trade_tick_value_loss": 1.0,
                "contract_size": 100,
                "margin_per_lot_buy": 230.0,
                "margin_per_lot_sell": 231.0,
                "currency_profit": "USD",
                "currency_margin": "USD",
                "volume_min": 0.01,
                "volume_max": 100,
                "volume_step": 0.01,
            },
        )



def test_failed_close_keeps_session_lock_until_positions_are_flat(session_db):
    session = quick_trading.start_quick_session("demo", 10)
    quick_trading.evaluate_quick_session(
        session["id"], realised_pnl=0, floating_pnl=0,
        now=datetime.fromisoformat(session["deadline_at"]),
    )
    failed = quick_trading.fail_quick_session(
        session["id"], "Broker close request timed out",
        all_session_positions_closed=False,
    )
    assert failed["status"] == "CLOSING"
    assert failed["failure_reason"] == "Broker close request timed out"
    with pytest.raises(ValueError, match="already has an active"):
        quick_trading.start_quick_session("demo", 20)


def test_confirmed_flat_failure_releases_session_lock(session_db):
    session = quick_trading.start_quick_session("demo", 10)
    quick_trading.evaluate_quick_session(
        session["id"], realised_pnl=0, floating_pnl=0,
        now=datetime.fromisoformat(session["deadline_at"]),
    )
    failed = quick_trading.fail_quick_session(
        session["id"], "Execution adapter stopped after verified closure",
        all_session_positions_closed=True,
    )
    assert failed["status"] == "FAILED"
    next_session = quick_trading.start_quick_session("demo", 20)
    assert next_session["status"] == "RUNNING"


def test_session_clock_reports_remaining_seconds(session_db, monkeypatch):
    fixed_now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(quick_trading, "_now", lambda: fixed_now)
    session = quick_trading.start_quick_session("demo", 10, now=fixed_now)
    assert session["elapsed_seconds"] == 0
    assert session["remaining_seconds"] == 60



@pytest.mark.parametrize("target", [float("nan"), float("inf"), float("-inf")])
def test_quick_session_api_rejects_non_finite_profit_targets(target):
    from pydantic import ValidationError
    from app.api.quick_routes import QuickSessionStartRequest

    with pytest.raises(ValidationError):
        QuickSessionStartRequest(profit_target=target)



def test_session_read_expires_elapsed_session_into_closing(session_db):
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    session = quick_trading.start_quick_session("demo", 10, now=now)
    expired_at = now + timedelta(minutes=31)
    assert quick_trading.expire_quick_sessions(now=expired_at) == 1
    refreshed = quick_trading.get_quick_session(session["id"])
    assert refreshed["status"] == "CLOSING"
    assert refreshed["close_reason"] == "MAXIMUM_DURATION_REACHED"
    assert refreshed["remaining_seconds"] == 0


def test_new_session_attempt_cannot_bypass_elapsed_unclosed_session(session_db):
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    quick_trading.start_quick_session("demo", 10, now=now)
    with pytest.raises(ValueError, match="already has an active"):
        quick_trading.start_quick_session(
            "demo", 20, now=now + timedelta(minutes=31)
        )
    active = quick_trading.get_active_quick_session("demo")
    assert active["status"] == "CLOSING"
    assert active["close_reason"] == "MAXIMUM_DURATION_REACHED"



def _usable_bridge_snapshot(*, trade_mode=4, quote_usable=True):
    return {
        "broker": "HEADWAY",
        "account_id": "123456",
        "connected": True,
        "trading_allowed": True,
        "account_snapshot_usable": True,
        "account_currency": "USD",
        "equity": 15000.0,
        "free_margin": 10000.0,
        "leverage": 1000,
        "instruments": [{
            "symbol": "XAUUSD",
            "bid": 2300.0,
            "ask": 2300.2,
            "tick_time_msc": 1765380000000,
            "quote_usable": quote_usable,
            "trade_mode": trade_mode,
            "trade_tick_size": 0.01,
            "trade_tick_value_loss": 1.0,
            "contract_size": 100.0,
            "margin_per_lot_buy": 230.0,
            "margin_per_lot_sell": 231.0,
            "currency_profit": "USD",
            "currency_margin": "USD",
            "volume_min": 0.01,
            "volume_max": 100.0,
            "volume_step": 0.01,
        }],
    }


@pytest.mark.parametrize(
    ("direction", "stop_loss", "expected_margin"),
    [("BUY", 2295.0, 230.0), ("SELL", 2305.0, 231.0)],
)
def test_bridge_aware_sizing_uses_fresh_quote_and_directional_margin(
    direction, stop_loss, expected_margin
):
    result = quick_trading.calculate_bridge_aware_volume(
        bridge_snapshot=_usable_bridge_snapshot(),
        symbol="XAUUSD",
        direction=direction,
        stop_loss=stop_loss,
        risk_budget_percent=0.1,
        existing_risk=0,
    )
    assert result["sizing"]["approved"] is True
    assert result["broker_inputs"]["margin_per_lot"] == expected_margin
    assert result["order_submission_enabled"] is False
    assert result["account_id"] == "123456"


def test_bridge_aware_sizing_rejects_stale_account_snapshot():
    snapshot = _usable_bridge_snapshot()
    snapshot["account_snapshot_usable"] = False
    with pytest.raises(ValueError, match="Fresh broker account"):
        quick_trading.calculate_bridge_aware_volume(
            bridge_snapshot=snapshot,
            symbol="XAUUSD",
            direction="BUY",
            stop_loss=2295,
            risk_budget_percent=0.1,
            existing_risk=0,
        )


def test_bridge_aware_sizing_rejects_stale_quote():
    with pytest.raises(ValueError, match="quote is stale"):
        quick_trading.calculate_bridge_aware_volume(
            bridge_snapshot=_usable_bridge_snapshot(quote_usable=False),
            symbol="XAUUSD",
            direction="BUY",
            stop_loss=2295,
            risk_budget_percent=0.1,
            existing_risk=0,
        )


def test_bridge_aware_sizing_respects_broker_directional_trade_mode():
    with pytest.raises(ValueError, match="does not permit SELL"):
        quick_trading.calculate_bridge_aware_volume(
            bridge_snapshot=_usable_bridge_snapshot(trade_mode=1),
            symbol="XAUUSD",
            direction="SELL",
            stop_loss=2305,
            risk_budget_percent=0.1,
            existing_risk=0,
        )



def test_bridge_aware_sizing_rejects_disabled_terminal_trading_permission():
    snapshot = _usable_bridge_snapshot()
    snapshot["trading_allowed"] = False
    with pytest.raises(ValueError, match="trading permission is disabled"):
        quick_trading.calculate_bridge_aware_volume(
            bridge_snapshot=snapshot,
            symbol="XAUUSD",
            direction="BUY",
            stop_loss=2295,
            risk_budget_percent=0.1,
            existing_risk=0,
        )



def test_closing_session_pnl_refresh_preserves_closing_state_and_reason(session_db):
    session = quick_trading.start_quick_session("demo", 10)
    closing = quick_trading.evaluate_quick_session(
        session["id"], realised_pnl=0, floating_pnl=0,
        now=datetime.fromisoformat(session["deadline_at"]),
    )
    assert closing["status"] == "CLOSING"
    reason = closing["close_reason"]
    refreshed = quick_trading.refresh_closing_quick_session_pnl(
        session["id"], realised_pnl=7.5, floating_pnl=-1.0, costs=0.5,
    )
    assert refreshed["status"] == "CLOSING"
    assert refreshed["close_reason"] == reason
    assert refreshed["net_session_pnl"] == pytest.approx(6.0)
    assert refreshed["realised_pnl"] == pytest.approx(7.5)
    assert refreshed["floating_pnl"] == pytest.approx(-1.0)
    assert refreshed["costs"] == pytest.approx(0.5)


def test_closing_pnl_refresh_rejects_running_or_completed_sessions(session_db):
    running = quick_trading.start_quick_session("demo", 10)
    with pytest.raises(ValueError, match="Only a CLOSING"):
        quick_trading.refresh_closing_quick_session_pnl(
            running["id"], realised_pnl=0, floating_pnl=0,
        )
    quick_trading.evaluate_quick_session(running["id"], realised_pnl=10, floating_pnl=0)
    quick_trading.complete_quick_session(running["id"], all_session_positions_closed=True)
    with pytest.raises(ValueError, match="Only a CLOSING"):
        quick_trading.refresh_closing_quick_session_pnl(
            running["id"], realised_pnl=99, floating_pnl=0,
        )



def test_quick_session_defaults_to_virtual_demo_mode(session_db):
    session = quick_trading.start_quick_session("demo", 25)
    assert session["execution_mode"] == "VIRTUAL_DEMO"


def test_quick_session_supports_broker_monitor_mode_without_enabling_execution(session_db):
    session = quick_trading.start_quick_session(
        "demo", 25, execution_mode="BROKER_EXECUTION",
    )
    assert session["execution_mode"] == "BROKER_EXECUTION"


def test_quick_session_rejects_unsupported_execution_mode(session_db):
    with pytest.raises(ValueError, match="execution mode"):
        quick_trading.start_quick_session(
            "demo", 25, execution_mode="LIVE_EXECUTION",
        )



def test_quick_session_schema_migrates_existing_rows_to_virtual_demo_mode(tmp_path, monkeypatch):
    import sqlite3
    from app.db import database

    path = tmp_path / "legacy-quick.db"
    monkeypatch.setattr(database, "DATABASE_PATH", path)
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE quick_trading_sessions (
            id TEXT PRIMARY KEY, account_id TEXT NOT NULL, profit_target REAL NOT NULL,
            started_at TEXT NOT NULL, deadline_at TEXT NOT NULL, status TEXT NOT NULL,
            realised_pnl REAL NOT NULL DEFAULT 0, floating_pnl REAL NOT NULL DEFAULT 0,
            costs REAL NOT NULL DEFAULT 0, net_session_pnl REAL NOT NULL DEFAULT 0,
            close_reason TEXT, close_requested_at TEXT, completed_at TEXT,
            failure_reason TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        )""")
        db.execute("""INSERT INTO quick_trading_sessions (
            id, account_id, profit_target, started_at, deadline_at, status,
            created_at, updated_at
        ) VALUES ('legacy-1', 'demo-1', 25, '2026-12-11T10:00:00+00:00',
                  '2026-12-11T10:30:00+00:00', 'RUNNING',
                  '2026-12-11T10:00:00+00:00', '2026-12-11T10:00:00+00:00')""")
    quick_trading.initialise_quick_session_schema()
    with sqlite3.connect(path) as db:
        row = db.execute(
            "SELECT execution_mode, equity_reference FROM quick_trading_sessions WHERE id = 'legacy-1'"
        ).fetchone()
    assert row[0] == "VIRTUAL_DEMO"
    assert row[1] is None
    legacy_session = quick_trading.get_quick_session("legacy-1")
    assert legacy_session["position_profit_targets"] is None
    assert legacy_session["profit_trailing_enabled"] is False



def test_latest_quick_session_preserves_completed_final_pnl(session_db):
    session = quick_trading.start_quick_session("demo", 25)
    quick_trading.evaluate_quick_session(
        session["id"], realised_pnl=30, floating_pnl=0,
    )
    quick_trading.complete_quick_session(
        session["id"], all_session_positions_closed=True,
    )
    latest = quick_trading.get_latest_quick_session("demo")
    assert latest["id"] == session["id"]
    assert latest["status"] == "COMPLETED"
    assert latest["net_session_pnl"] == pytest.approx(30.0)
    assert latest["execution_mode"] == "VIRTUAL_DEMO"



def test_quick_session_schema_migration_preserves_broker_bound_sessions(tmp_path, monkeypatch):
    import sqlite3
    from app.db import database

    path = tmp_path / "legacy-broker-quick.db"
    monkeypatch.setattr(database, "DATABASE_PATH", path)
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE quick_trading_sessions (
            id TEXT PRIMARY KEY, account_id TEXT NOT NULL, profit_target REAL NOT NULL,
            started_at TEXT NOT NULL, deadline_at TEXT NOT NULL, status TEXT NOT NULL,
            realised_pnl REAL NOT NULL DEFAULT 0, floating_pnl REAL NOT NULL DEFAULT 0,
            costs REAL NOT NULL DEFAULT 0, net_session_pnl REAL NOT NULL DEFAULT 0,
            close_reason TEXT, close_requested_at TEXT, completed_at TEXT,
            failure_reason TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        )""")
        db.execute("""INSERT INTO quick_trading_sessions (
            id, account_id, profit_target, started_at, deadline_at, status,
            created_at, updated_at
        ) VALUES ('broker-legacy', 'demo-1', 25, '2026-12-11T10:00:00+00:00',
                  '2026-12-11T10:30:00+00:00', 'RUNNING',
                  '2026-12-11T10:00:00+00:00', '2026-12-11T10:00:00+00:00')""")
        db.execute("""CREATE TABLE quick_session_execution_ownership (
            session_id TEXT PRIMARY KEY
        )""")
        db.execute(
            "INSERT INTO quick_session_execution_ownership (session_id) VALUES ('broker-legacy')"
        )
    quick_trading.initialise_quick_session_schema()
    with sqlite3.connect(path) as db:
        row = db.execute(
            "SELECT execution_mode FROM quick_trading_sessions WHERE id = 'broker-legacy'"
        ).fetchone()
    assert row[0] == "BROKER_EXECUTION"



def test_quick_session_schema_repairs_previously_migrated_broker_bound_rows(tmp_path, monkeypatch):
    import sqlite3
    from app.db import database

    path = tmp_path / "already-migrated-broker-quick.db"
    monkeypatch.setattr(database, "DATABASE_PATH", path)
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE quick_trading_sessions (
            id TEXT PRIMARY KEY, account_id TEXT NOT NULL,
            execution_mode TEXT NOT NULL DEFAULT 'VIRTUAL_DEMO',
            profit_target REAL NOT NULL, started_at TEXT NOT NULL,
            deadline_at TEXT NOT NULL, status TEXT NOT NULL,
            realised_pnl REAL NOT NULL DEFAULT 0, floating_pnl REAL NOT NULL DEFAULT 0,
            costs REAL NOT NULL DEFAULT 0, net_session_pnl REAL NOT NULL DEFAULT 0,
            close_reason TEXT, close_requested_at TEXT, completed_at TEXT,
            failure_reason TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        )""")
        db.execute("""INSERT INTO quick_trading_sessions (
            id, account_id, execution_mode, profit_target, started_at,
            deadline_at, status, created_at, updated_at
        ) VALUES ('broker-already-migrated', 'demo-1', 'VIRTUAL_DEMO', 25,
                  '2026-12-11T10:00:00+00:00', '2026-12-11T10:30:00+00:00',
                  'RUNNING', '2026-12-11T10:00:00+00:00', '2026-12-11T10:00:00+00:00')""")
        db.execute("""CREATE TABLE quick_session_execution_ownership (
            session_id TEXT PRIMARY KEY
        )""")
        db.execute(
            "INSERT INTO quick_session_execution_ownership (session_id) VALUES ('broker-already-migrated')"
        )

    quick_trading.initialise_quick_session_schema()
    with sqlite3.connect(path) as db:
        row = db.execute(
            "SELECT execution_mode FROM quick_trading_sessions WHERE id = 'broker-already-migrated'"
        ).fetchone()
    assert row[0] == "BROKER_EXECUTION"

from datetime import datetime, timezone

import pytest

from app.services import demo_account, quick_demo_runtime, quick_trading, trading_control


@pytest.fixture
def runtime_db(tmp_path, monkeypatch):
    from app.db import database

    path = tmp_path / "quick-demo-runtime.db"
    monkeypatch.setattr(database, "DATABASE_PATH", path)
    monkeypatch.setattr(demo_account, "DATABASE_PATH", path)
    monkeypatch.setattr(trading_control, "DATABASE_PATH", path)
    demo_account.initialise_demo_schema()
    quick_trading.initialise_quick_session_schema()
    trading_control.initialise_control_schema()
    return path


def _create_runtime_position(
    account, session, *, quantity=1000.0, setup_id="quick-setup-1",
):
    return demo_account.open_simulated_position(
        account_id=account["id"],
        symbol="EURUSD",
        direction="BUY",
        quantity=quantity,
        entry_price=1.10000,
        leverage=10,
        stop_loss=1.09000,
        target_price=1.20000,
        quick_session_id=session["id"],
        setup_id=setup_id,
    )


def _fresh_feed(monkeypatch, close_price=1.12000):
    from app.services import market_data, setup_engine

    monkeypatch.setattr(
        market_data, "get_market_data",
        lambda *args, **kwargs: [{
            "timestamp": "2026-12-11T18:00:00+00:00",
            "close": close_price,
        }],
    )
    monkeypatch.setattr(
        setup_engine, "market_data_freshness",
        lambda timestamp, timeframe: {"status": "fresh", "age_seconds": 1},
    )


def test_quick_demo_runtime_closes_only_session_owned_positions_after_target(
    runtime_db, monkeypatch
):
    monkeypatch.setattr(
        "app.services.learning.record_demo_learning_observation",
        lambda position_id: {"status": "recorded"},
    )
    account = demo_account.create_demo_account(
        name="Quick Demo Runtime",
        starting_balance=10_000,
        leverage_ceiling=10,
    )
    session = quick_trading.start_quick_session(account["id"], 10)
    owned = _create_runtime_position(account, session)
    manual = demo_account.open_simulated_position(
        account_id=account["id"],
        symbol="EURUSD",
        direction="BUY",
        quantity=10.0,
        entry_price=1.10000,
        leverage=10,
        stop_loss=1.09000,
        target_price=1.20000,
    )
    demo_account.mark_simulated_position(owned["position_id"], 1.12000)
    demo_account.mark_simulated_position(manual["position_id"], 1.11000)
    trading_control.set_control("AUTONOMOUS_DEMO")
    _fresh_feed(monkeypatch, 1.12000)

    result = quick_demo_runtime.process_quick_demo_session(
        session["id"], source="mt5_bridge:headway:6475712",
    )

    assert result["status"] == "completed"
    assert result["session"]["status"] == "COMPLETED"
    assert result["session"]["net_session_pnl"] == pytest.approx(20.0)
    assert result["broker_orders_enabled"] is False
    assert result["order_submission_enabled"] is False
    assert result["virtual_position_management_enabled"] is True
    assert result["broker_position_closure_enabled"] is False
    owned_after = demo_account.list_demo_positions(account["id"], "CLOSED")
    assert [item["id"] for item in owned_after] == [owned["position_id"]]
    manual_open = demo_account.list_demo_positions(account["id"], "OPEN")
    assert [item["id"] for item in manual_open] == [manual["position_id"]]
    assert trading_control.get_control()["mode"] == "MONITOR_ONLY"


def test_quick_demo_runtime_waits_for_fresh_price_before_closing(
    runtime_db, monkeypatch
):
    account = demo_account.create_demo_account(
        name="Quick Demo Stale Feed",
        starting_balance=10_000,
        leverage_ceiling=10,
    )
    session = quick_trading.start_quick_session(account["id"], 10)
    position = _create_runtime_position(account, session)
    demo_account.mark_simulated_position(position["position_id"], 1.12000)
    quick_trading.evaluate_quick_session(
        session["id"], realised_pnl=10, floating_pnl=0,
    )
    from app.services import market_data, setup_engine
    monkeypatch.setattr(market_data, "get_market_data", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        setup_engine, "market_data_freshness",
        lambda timestamp, timeframe: {"status": "stale"},
    )

    result = quick_demo_runtime.process_quick_demo_session(
        session["id"], source="mt5_bridge:headway:6475712",
    )

    assert result["status"] == "closing_waiting_for_fresh_price"
    assert result["session"]["status"] == "CLOSING"
    assert result["open_session_position_count"] == 1
    assert result["session"]["net_session_pnl"] == pytest.approx(10.0)
    assert demo_account.list_demo_positions(account["id"], "OPEN")[0]["id"] == position["position_id"]


def test_quick_demo_runtime_refuses_broker_monitor_session(runtime_db):
    account = demo_account.create_demo_account(
        name="Broker Monitor Session",
        starting_balance=10_000,
        leverage_ceiling=10,
    )
    session = quick_trading.start_quick_session(
        account["id"], 10, execution_mode="BROKER_MONITOR_ONLY",
    )
    with pytest.raises(ValueError, match="VIRTUAL_DEMO"):
        quick_demo_runtime.process_quick_demo_session(session["id"], source=None)


def test_quick_demo_position_open_requires_running_virtual_session(runtime_db):
    account = demo_account.create_demo_account(
        name="Quick Demo Session Guard",
        starting_balance=10_000,
        leverage_ceiling=10,
    )
    session = quick_trading.start_quick_session(account["id"], 10)
    quick_trading.evaluate_quick_session(
        session["id"], realised_pnl=10, floating_pnl=0,
    )
    with pytest.raises(ValueError, match="RUNNING VIRTUAL_DEMO"):
        demo_account.open_simulated_position(
            account_id=account["id"],
            symbol="EURUSD",
            direction="BUY",
            quantity=1000,
            entry_price=1.1,
            leverage=10,
            stop_loss=1.09,
            quick_session_id=session["id"],
            setup_id="quick-setup-closed",
        )



def test_quick_demo_feed_gate_blocks_new_entries_when_open_positions_are_unmonitored(
    runtime_db, monkeypatch
):
    account = demo_account.create_demo_account(
        name="Quick Demo Feed Gate", starting_balance=10_000, leverage_ceiling=10,
    )
    session = quick_trading.start_quick_session(account["id"], 25)
    _create_runtime_position(account, session)
    from app.services import market_data, setup_engine
    monkeypatch.setattr(market_data, "get_market_data", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        setup_engine, "market_data_freshness",
        lambda timestamp, timeframe: {"status": "stale"},
    )

    ready, feeds = quick_demo_runtime.quick_demo_session_feed_ready(
        session["id"], source="mt5_bridge:headway:6475712",
    )
    assert ready is False
    assert feeds["EURUSD"]["status"] == "feed_unavailable"

    _fresh_feed(monkeypatch, 1.10100)
    ready, feeds = quick_demo_runtime.quick_demo_session_feed_ready(
        session["id"], source="mt5_bridge:headway:6475712",
    )
    assert ready is True
    assert feeds["EURUSD"]["status"] == "fresh"



def test_quick_demo_position_open_rechecks_deadline_inside_account_transaction(runtime_db):
    from datetime import timedelta

    account = demo_account.create_demo_account(
        name="Quick Demo Expired Deadline",
        starting_balance=10_000,
        leverage_ceiling=10,
    )
    expired_start = datetime.now(timezone.utc) - timedelta(minutes=31)
    session = quick_trading.start_quick_session(
        account["id"], 25, now=expired_start,
    )
    with pytest.raises(ValueError, match="deadline has passed"):
        demo_account.open_simulated_position(
            account_id=account["id"],
            symbol="EURUSD",
            direction="BUY",
            quantity=100,
            entry_price=1.1,
            leverage=10,
            stop_loss=1.09,
            quick_session_id=session["id"],
            setup_id="setup-expired",
        )
    assert demo_account.list_demo_positions(account["id"], "OPEN") == []



def test_quick_demo_runtime_does_not_trigger_target_from_stale_floating_pnl(
    runtime_db, monkeypatch
):
    account = demo_account.create_demo_account(
        name="Quick Demo Stale PnL",
        starting_balance=10_000,
        leverage_ceiling=10,
    )
    session = quick_trading.start_quick_session(account["id"], 10)
    position = _create_runtime_position(account, session)
    demo_account.mark_simulated_position(position["position_id"], 1.12000)
    from app.services import market_data
    monkeypatch.setattr(market_data, "get_market_data", lambda *args, **kwargs: [])

    result = quick_demo_runtime.process_quick_demo_session(
        session["id"], source="mt5_bridge:headway:6475712",
    )

    assert result["status"] == "running"
    assert result["session"]["status"] == "RUNNING"
    assert result["session"]["net_session_pnl"] == pytest.approx(0.0)
    assert result["blocked_symbols"] == ["EURUSD"]
    assert demo_account.list_demo_positions(account["id"], "OPEN")[0]["id"] == position["position_id"]



def test_quick_demo_deadline_stops_session_when_position_feed_is_stale(runtime_db, monkeypatch):
    from datetime import timedelta
    from app.db import database
    from app.services import market_data

    account = demo_account.create_demo_account(
        name="Quick Demo Deadline With Stale Feed",
        starting_balance=10_000,
        leverage_ceiling=10,
    )
    session = quick_trading.start_quick_session(account["id"], 10)
    position = _create_runtime_position(account, session)
    demo_account.mark_simulated_position(position["position_id"], 1.12000)

    expired_deadline = datetime.now(timezone.utc) - timedelta(seconds=5)
    with database.get_connection() as db:
        db.execute(
            "UPDATE quick_trading_sessions SET deadline_at = ? WHERE id = ?",
            (expired_deadline.isoformat(), session["id"]),
        )

    monkeypatch.setattr(market_data, "get_market_data", lambda *args, **kwargs: [])

    result = quick_demo_runtime.process_quick_demo_session(
        session["id"], source="mt5_bridge:headway:6475712",
    )

    assert result["status"] == "closing_waiting_for_fresh_price"
    assert result["session"]["status"] == "CLOSING"
    assert result["session"]["close_reason"] == "MAXIMUM_DURATION_REACHED"
    assert result["session"]["net_session_pnl"] == pytest.approx(0.0)
    assert result["open_session_position_count"] == 1

def test_quick_demo_end_to_end_dispatch_monitor_and_confirmed_close(runtime_db, monkeypatch):
    from app.services import (
        activity_log, demo_pending_queue, demo_sizing_profile, setup_engine,
    )

    # All persistent services in this integration path share the isolated test DB.
    monkeypatch.setattr(demo_pending_queue, "DATABASE_PATH", runtime_db)
    monkeypatch.setattr(demo_sizing_profile, "DATABASE_PATH", runtime_db)
    monkeypatch.setattr(setup_engine, "DATABASE_PATH", runtime_db)
    monkeypatch.setattr(activity_log, "DATABASE_PATH", runtime_db)
    monkeypatch.setattr(
        "app.services.learning.record_demo_learning_observation",
        lambda position_id: {"status": "recorded"},
    )

    account = demo_account.create_demo_account(
        name="Quick Demo End-to-End",
        starting_balance=10_000,
        leverage_ceiling=10,
    )
    demo_sizing_profile.save_profile(
        account["id"], quantity=0.01, leverage=1,
        max_concurrent_positions=1, enabled=True,
    )
    session = quick_trading.start_quick_session(account["id"], 10)
    trading_control.set_control("AUTONOMOUS_DEMO")

    setup = {
        "id": "e2e-quick-setup",
        "status": "PENDING",
        "source": "mt5_bridge:headway:test",
        "symbol": "EURUSD",
        "direction": "BUY",
        "entry_price": 1.10000,
        "stop_loss": 1.09000,
        "target_1": 1.12000,
    }
    monkeypatch.setattr(setup_engine, "get_setup", lambda setup_id: setup)
    dispatched = demo_pending_queue.dispatch_research_setup_to_demo_if_enabled(
        setup, source="mt5_bridge:headway:test",
    )

    assert dispatched["status"] == "dispatched"
    assert dispatched["quick_session_id"] == session["id"]
    assert dispatched["broker_orders_enabled"] is False
    position_id = dispatched["result"]["position_id"]
    opened = demo_account.list_demo_positions(account["id"], "OPEN")
    assert [item["id"] for item in opened] == [position_id]
    with demo_account.connect() as db:
        ownership = db.execute(
            """
            SELECT session_id, setup_id
            FROM kitt_quick_demo_positions
            WHERE position_id = ?
            """,
            (position_id,),
        ).fetchone()
    assert ownership["session_id"] == session["id"]
    assert ownership["setup_id"] == setup["id"]

    _fresh_feed(monkeypatch, close_price=1.12000)
    managed = quick_demo_runtime.process_quick_demo_session(
        session["id"], source="mt5_bridge:headway:test",
    )

    assert managed["status"] == "completed"
    assert managed["session"]["status"] == "COMPLETED"
    assert managed["open_session_position_count"] == 0
    assert len(managed["positions_closed"]) == 1
    assert managed["broker_orders_enabled"] is False
    assert managed["broker_position_closure_enabled"] is False
    closed = demo_account.list_demo_positions(account["id"], "CLOSED")
    assert [item["id"] for item in closed] == [position_id]
    assert closed[0]["close_price"] == pytest.approx(1.12000)
    assert managed["session"]["net_session_pnl"] >= 10

def test_active_quick_demo_session_recovers_after_runtime_restart(runtime_db, monkeypatch):
    account = demo_account.create_demo_account(
        name="Quick Demo Restart Recovery", starting_balance=10_000,
        leverage_ceiling=10,
    )
    session = quick_trading.start_quick_session(account["id"], 10)
    position = _create_runtime_position(account, session)
    quick_trading.evaluate_quick_session(
        session["id"], realised_pnl=10, floating_pnl=0,
    )
    trading_control.set_control("AUTONOMOUS_DEMO")
    _fresh_feed(monkeypatch, close_price=1.10500)

    # A new worker has no in-memory session state; it must rediscover the
    # persisted CLOSING session and its session-owned virtual position.
    recovered = quick_demo_runtime.process_active_quick_demo_sessions(
        source="mt5_bridge:headway:6475712",
    )

    assert recovered["sessions_considered"] == 1
    assert recovered["sessions_completed"] == 1
    assert recovered["results"][0]["status"] == "completed"
    assert recovered["results"][0]["session"]["status"] == "COMPLETED"
    assert recovered["results"][0]["open_session_position_count"] == 0
    assert demo_account.list_demo_positions(account["id"], "OPEN") == []
    closed = demo_account.list_demo_positions(account["id"], "CLOSED")
    assert [item["id"] for item in closed] == [position["position_id"]]
    assert recovered["broker_orders_enabled"] is False
    assert recovered["broker_position_closure_enabled"] is False



def test_demo_account_metrics_recover_after_partial_position_close(runtime_db, monkeypatch):
    monkeypatch.setattr(
        "app.services.learning.record_demo_learning_observation",
        lambda position_id: {"status": "recorded"},
    )
    account = demo_account.create_demo_account(
        name="Quick Demo Account Recovery",
        starting_balance=10_000,
        leverage_ceiling=10,
    )
    first = demo_account.open_simulated_position(
        account_id=account["id"], symbol="EURUSD", direction="BUY",
        quantity=1000, entry_price=1.10000, leverage=10,
        stop_loss=1.09000, target_price=1.20000,
    )
    second = demo_account.open_simulated_position(
        account_id=account["id"], symbol="EURUSD", direction="BUY",
        quantity=2000, entry_price=1.10000, leverage=10,
        stop_loss=1.09000, target_price=1.20000,
    )

    demo_account.mark_simulated_position(first["position_id"], 1.12000)
    demo_account.mark_simulated_position(second["position_id"], 1.09500)

    # Re-reading through fresh database connections simulates a worker restart.
    before_close = demo_account.account_metrics(account["id"])
    assert before_close["balance"] == pytest.approx(10_000.00)
    assert before_close["equity"] == pytest.approx(10_010.00)
    assert before_close["unrealised_pnl"] == pytest.approx(10.00)
    assert before_close["used_margin"] == pytest.approx(330.00)
    assert before_close["free_margin"] == pytest.approx(9_680.00)
    assert before_close["open_positions"] == 2

    closed = demo_account.close_simulated_position(
        first["position_id"], 1.11500, "RECOVERY_PARTIAL_CLOSE",
    )
    assert closed["realised_pnl"] == pytest.approx(15.00)

    # A second fresh read must combine realised balance with only the
    # still-open position's persisted floating P/L and margin.
    after_close = demo_account.account_metrics(account["id"])
    assert after_close["balance"] == pytest.approx(10_015.00)
    assert after_close["equity"] == pytest.approx(10_005.00)
    assert after_close["unrealised_pnl"] == pytest.approx(-10.00)
    assert after_close["used_margin"] == pytest.approx(220.00)
    assert after_close["free_margin"] == pytest.approx(9_785.00)
    assert after_close["open_positions"] == 1

    with demo_account.connect() as db:
        account_row = db.execute(
            "SELECT balance, equity FROM kitt_demo_accounts WHERE id = ?",
            (account["id"],),
        ).fetchone()
        ledger = db.execute(
            """SELECT event_type, reference_id, amount, balance_after
               FROM kitt_demo_ledger WHERE account_id = ?
               ORDER BY id ASC""",
            (account["id"],),
        ).fetchall()
    assert float(account_row["balance"]) == pytest.approx(after_close["balance"])
    assert float(account_row["equity"]) == pytest.approx(after_close["equity"])
    assert [row["event_type"] for row in ledger] == [
        "ACCOUNT_CREATED", "POSITION_OPENED", "POSITION_OPENED",
        "POSITION_CLOSED",
    ]
    assert ledger[-1]["reference_id"] == first["position_id"]
    assert float(ledger[-1]["amount"]) == pytest.approx(15.00)
    assert float(ledger[-1]["balance_after"]) == pytest.approx(10_015.00)
    assert demo_account.list_demo_positions(account["id"], "OPEN")[0]["id"] == second["position_id"]


def test_repeated_quick_demo_monitor_cycles_do_not_realise_positions_twice(
    runtime_db, monkeypatch
):
    monkeypatch.setattr(
        "app.services.learning.record_demo_learning_observation",
        lambda position_id: {"status": "recorded"},
    )
    account = demo_account.create_demo_account(
        name="Quick Demo Idempotent Monitor",
        starting_balance=10_000,
        leverage_ceiling=10,
    )
    session = quick_trading.start_quick_session(account["id"], 10)
    first = _create_runtime_position(account, session, quantity=1000)
    second = _create_runtime_position(
        account, session, quantity=2000, setup_id="quick-setup-2",
    )
    trading_control.set_control("AUTONOMOUS_DEMO")
    _fresh_feed(monkeypatch, close_price=1.12000)

    first_cycle = quick_demo_runtime.process_quick_demo_session(
        session["id"], source="mt5_bridge:headway:6475712",
    )
    second_cycle = quick_demo_runtime.process_quick_demo_session(
        session["id"], source="mt5_bridge:headway:6475712",
    )

    assert first_cycle["status"] == "completed"
    assert first_cycle["session"]["net_session_pnl"] == pytest.approx(60.0)
    assert second_cycle["status"] == "completed"
    assert second_cycle["session"]["status"] == "COMPLETED"
    assert second_cycle.get("positions_closed", []) == []
    assert demo_account.account_metrics(account["id"])["balance"] == pytest.approx(10_060.0)
    assert demo_account.account_metrics(account["id"])["open_positions"] == 0

    closed = demo_account.list_demo_positions(account["id"], "CLOSED")
    assert {item["id"] for item in closed} == {
        first["position_id"], second["position_id"],
    }
    with demo_account.connect() as db:
        close_events = db.execute(
            """SELECT reference_id, COUNT(*) AS total
               FROM kitt_demo_ledger
               WHERE account_id = ? AND event_type = 'POSITION_CLOSED'
               GROUP BY reference_id""",
            (account["id"],),
        ).fetchall()
    assert {row["reference_id"]: row["total"] for row in close_events} == {
        first["position_id"]: 1,
        second["position_id"]: 1,
    }



def test_quick_demo_closing_session_recovers_after_interrupted_multi_position_close(
    runtime_db, monkeypatch
):
    monkeypatch.setattr(
        "app.services.learning.record_demo_learning_observation",
        lambda position_id: {"status": "recorded"},
    )
    account = demo_account.create_demo_account(
        name="Quick Demo Interrupted Close Recovery",
        starting_balance=10_000,
        leverage_ceiling=10,
    )
    session = quick_trading.start_quick_session(account["id"], 10)
    first = _create_runtime_position(
        account, session, quantity=1000, setup_id="recovery-setup-1",
    )
    second = _create_runtime_position(
        account, session, quantity=2000, setup_id="recovery-setup-2",
    )
    trading_control.set_control("AUTONOMOUS_DEMO")
    _fresh_feed(monkeypatch, close_price=1.12000)

    real_close = quick_demo_runtime.close_simulated_position
    attempted = []

    def interrupt_second_close(position_id, close_price, reason):
        attempted.append(position_id)
        if position_id == second["position_id"]:
            raise ValueError("simulated worker interruption before close")
        return real_close(position_id, close_price, reason)

    monkeypatch.setattr(
        quick_demo_runtime, "close_simulated_position", interrupt_second_close,
    )
    interrupted = quick_demo_runtime.process_quick_demo_session(
        session["id"], source="mt5_bridge:headway:6475712",
    )

    assert attempted == [first["position_id"], second["position_id"]]
    assert interrupted["status"] == "closing_waiting_for_fresh_price"
    assert interrupted["session"]["status"] == "CLOSING"
    assert interrupted["open_session_position_count"] == 1
    assert {item["id"] for item in demo_account.list_demo_positions(
        account["id"], "CLOSED",
    )} == {first["position_id"]}
    assert [item["id"] for item in demo_account.list_demo_positions(
        account["id"], "OPEN",
    )] == [second["position_id"]]

    # Restore the real close operation, as a replacement worker would use.
    monkeypatch.setattr(
        quick_demo_runtime, "close_simulated_position", real_close,
    )
    recovered = quick_demo_runtime.process_quick_demo_session(
        session["id"], source="mt5_bridge:headway:6475712",
    )

    assert recovered["status"] == "completed"
    assert recovered["session"]["status"] == "COMPLETED"
    assert recovered["open_session_position_count"] == 0
    assert demo_account.account_metrics(account["id"])["balance"] == pytest.approx(
        10_060.0,
    )
    assert demo_account.account_metrics(account["id"])["open_positions"] == 0

    with demo_account.connect() as db:
        close_events = db.execute(
            """SELECT reference_id, COUNT(*) AS total
               FROM kitt_demo_ledger
               WHERE account_id = ? AND event_type = 'POSITION_CLOSED'
               GROUP BY reference_id""",
            (account["id"],),
        ).fetchall()
    assert {row["reference_id"]: row["total"] for row in close_events} == {
        first["position_id"]: 1,
        second["position_id"]: 1,
    }
    assert recovered["broker_orders_enabled"] is False
    assert recovered["broker_position_closure_enabled"] is False



@pytest.mark.parametrize(
    ("direction", "stop_loss", "target_price", "market_price", "expected_reason"),
    [
        ("BUY", 1.09000, 1.20000, 1.08000, "STOP_REFERENCE_REACHED"),
        ("BUY", 1.09000, 1.20000, 1.21000, "TARGET_REFERENCE_REACHED"),
        ("SELL", 1.11000, 1.00000, 1.12000, "STOP_REFERENCE_REACHED"),
        ("SELL", 1.11000, 1.00000, 0.99000, "TARGET_REFERENCE_REACHED"),
    ],
)
def test_quick_demo_session_enforces_directional_stop_and_target_references(
    runtime_db, monkeypatch, direction, stop_loss, target_price,
    market_price, expected_reason,
):
    monkeypatch.setattr(
        "app.services.learning.record_demo_learning_observation",
        lambda position_id: {"status": "recorded"},
    )
    account = demo_account.create_demo_account(
        name="Quick Demo Stop Target Validation",
        starting_balance=10_000,
        leverage_ceiling=10,
    )
    session = quick_trading.start_quick_session(account["id"], 10_000)
    opened = demo_account.open_simulated_position(
        account_id=account["id"],
        symbol="EURUSD",
        direction=direction,
        quantity=1000,
        entry_price=1.10000,
        leverage=10,
        stop_loss=stop_loss,
        target_price=target_price,
        quick_session_id=session["id"],
        setup_id=f"{direction}-{expected_reason}",
    )
    trading_control.set_control("AUTONOMOUS_DEMO")
    _fresh_feed(monkeypatch, close_price=market_price)

    result = quick_demo_runtime.process_quick_demo_session(
        session["id"], source="mt5_bridge:headway:6475712",
    )

    assert result["status"] == "running"
    assert result["session"]["status"] == "RUNNING"
    assert result["open_session_position_count"] == 0
    assert len(result["positions_closed"]) == 1
    assert result["positions_closed"][0]["position_id"] == opened["position_id"]
    closed = demo_account.list_demo_positions(account["id"], "CLOSED")
    assert len(closed) == 1
    assert closed[0]["close_price"] == pytest.approx(market_price)
    with demo_account.connect() as db:
        event = db.execute(
            """SELECT description FROM kitt_demo_ledger
               WHERE account_id = ? AND event_type = 'POSITION_CLOSED'
                 AND reference_id = ?""",
            (account["id"], opened["position_id"]),
        ).fetchone()
    assert event["description"] == expected_reason
    assert result["broker_orders_enabled"] is False
    assert result["broker_position_closure_enabled"] is False



def test_concurrent_quick_demo_close_realises_position_and_ledger_once(
    runtime_db, monkeypatch,
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    monkeypatch.setattr(
        "app.services.learning.record_demo_learning_observation",
        lambda position_id: {"status": "recorded"},
    )
    account = demo_account.create_demo_account(
        name="Concurrent Quick Demo Close",
        starting_balance=10_000,
        leverage_ceiling=10,
    )
    opened = demo_account.open_simulated_position(
        account_id=account["id"],
        symbol="EURUSD",
        direction="BUY",
        quantity=1000,
        entry_price=1.10000,
        leverage=10,
        stop_loss=1.09000,
        target_price=1.20000,
    )
    barrier = Barrier(2)

    def close_position():
        barrier.wait(timeout=5)
        try:
            return demo_account.close_simulated_position(
                opened["position_id"], 1.11500, "CONCURRENT_TEST_CLOSE",
            )
        except ValueError as error:
            return {"status": "already_closed", "error": str(error)}

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: close_position(), range(2)))

    assert sum(item["status"] == "closed" for item in results) == 1
    assert sum(item["status"] == "already_closed" for item in results) == 1
    assert demo_account.get_account(account["id"])["balance"] == pytest.approx(10_015.0)
    closed = demo_account.list_demo_positions(account["id"], "CLOSED")
    assert len(closed) == 1
    assert closed[0]["realised_pnl"] == pytest.approx(15.0)
    with demo_account.connect() as db:
        events = db.execute(
            """SELECT COUNT(*) AS total FROM kitt_demo_ledger
               WHERE account_id = ? AND event_type = 'POSITION_CLOSED'
                 AND reference_id = ?""",
            (account["id"], opened["position_id"]),
        ).fetchone()
    assert events["total"] == 1

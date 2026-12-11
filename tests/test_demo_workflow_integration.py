import pytest
from app.services import demo_account, demo_pending_queue, demo_position_monitor


def test_research_request_to_demo_position_monitor_and_ledger(
    tmp_path, monkeypatch
):
    account_db = tmp_path / "accounts.db"
    queue_db = tmp_path / "queue.db"
    monkeypatch.setattr(demo_account, "DATABASE_PATH", account_db)
    monkeypatch.setattr(demo_pending_queue, "DATABASE_PATH", queue_db)
    monkeypatch.setattr(demo_pending_queue, "autonomous_demo_allowed", lambda: True)
    monkeypatch.setattr(
        demo_pending_queue,
        "assess_demo_position",
        lambda **_kwargs: {
            "approved": True,
            "reason": "Integration-test risk approval.",
        },
    )
    monkeypatch.setattr(
        "app.services.demo_sizing_profile.get_profile",
        lambda _account_id: (_ for _ in ()).throw(
            ValueError("No sizing profile configured.")
        ),
    )
    monkeypatch.setattr(demo_pending_queue, "record_activity", lambda **_kwargs: None)
    monkeypatch.setattr(demo_position_monitor, "record_activity", lambda **_kwargs: None)

    account = demo_account.create_demo_account(
        name="Workflow Integration",
        starting_balance=10_000,
        leverage_ceiling=5,
    )

    queued = demo_pending_queue.submit_demo_request(
        account_id=account["id"],
        symbol="EURUSD",
        direction="BUY",
        quantity=100.0,
        entry_price=1.1000,
        stop_loss=1.0900,
        target_price=1.1200,
        leverage=1,
        setup_id=None,
    )

    assert queued["status"] == "PROCESSED"
    assert len(demo_account.list_demo_positions(account["id"], "OPEN")) == 1

    monitored = demo_position_monitor.monitor_account_positions(
        account["id"],
        {"EURUSD": 1.1200},
    )

    assert monitored["account_id"] == account["id"]
    assert monitored["positions_checked"] == 1
    assert monitored["results"][0]["status"] == "CLOSED"
    assert monitored["results"][0]["reason"] == "TARGET_REFERENCE_REACHED"
    assert demo_account.list_demo_positions(account["id"], "OPEN") == []

    closed = demo_account.list_demo_positions(account["id"], "CLOSED")
    assert len(closed) == 1
    assert closed[0]["realised_pnl"] > 0

    history = demo_account.account_history(account["id"])
    events = {item["event_type"] for item in history}
    assert {"ACCOUNT_CREATED", "POSITION_OPENED", "POSITION_CLOSED"} <= events
    metrics = demo_account.account_metrics(account["id"])
    assert metrics["account_id"] == account["id"]
    assert metrics["open_positions"] == 0
    assert metrics["balance"] > 10_000


def test_risk_rejection_never_creates_a_virtual_position(tmp_path, monkeypatch):
    monkeypatch.setattr(demo_account, "DATABASE_PATH", tmp_path / "accounts.db")
    monkeypatch.setattr(demo_pending_queue, "DATABASE_PATH", tmp_path / "queue.db")
    monkeypatch.setattr(demo_pending_queue, "autonomous_demo_allowed", lambda: True)
    monkeypatch.setattr(
        demo_pending_queue,
        "assess_demo_position",
        lambda **_kwargs: {
            "approved": False,
            "reason": "Integration-test risk rejection.",
        },
    )
    monkeypatch.setattr(
        "app.services.demo_sizing_profile.get_profile",
        lambda _account_id: (_ for _ in ()).throw(
            ValueError("No sizing profile configured.")
        ),
    )
    monkeypatch.setattr(demo_pending_queue, "record_activity", lambda **_kwargs: None)

    account = demo_account.create_demo_account(
        name="Rejected Workflow",
        starting_balance=10_000,
        leverage_ceiling=5,
    )
    result = demo_pending_queue.submit_demo_request(
        account_id=account["id"],
        symbol="XAUUSD",
        direction="SELL",
        quantity=0.01,
        entry_price=2650.0,
        stop_loss=2660.0,
        target_price=2630.0,
        leverage=1,
    )

    assert result["status"] == "REJECTED"
    assert result["reason"] == "Integration-test risk rejection."
    assert demo_account.list_demo_positions(account["id"], "OPEN") == []
    assert demo_account.account_metrics(account["id"])["open_positions"] == 0



def test_closed_demo_position_is_automatically_recorded_for_learning(
    tmp_path, monkeypatch
):
    import sqlite3
    from app.services import learning

    account_db = tmp_path / "accounts.db"
    queue_db = tmp_path / "queue.db"
    monkeypatch.setattr(demo_account, "DATABASE_PATH", account_db)
    monkeypatch.setattr(demo_pending_queue, "DATABASE_PATH", queue_db)
    monkeypatch.setattr(demo_pending_queue, "autonomous_demo_allowed", lambda: True)
    monkeypatch.setattr(
        demo_pending_queue,
        "assess_demo_position",
        lambda **_kwargs: {"approved": True, "reason": "test approval"},
    )
    monkeypatch.setattr(
        "app.services.demo_sizing_profile.get_profile",
        lambda _account_id: (_ for _ in ()).throw(ValueError("No profile.")),
    )
    monkeypatch.setattr(demo_pending_queue, "record_activity", lambda **_kwargs: None)

    def learning_connection():
        connection = sqlite3.connect(account_db)
        connection.row_factory = sqlite3.Row
        return connection

    monkeypatch.setattr(learning, "get_connection", learning_connection)

    account = demo_account.create_demo_account(
        name="Learning Integration",
        starting_balance=10_000,
        leverage_ceiling=5,
    )
    queued = demo_pending_queue.submit_demo_request(
        account_id=account["id"],
        symbol="EURUSD",
        direction="BUY",
        quantity=100,
        entry_price=1.1,
        stop_loss=1.09,
        target_price=1.12,
        leverage=1,
    )
    assert queued["status"] == "PROCESSED"
    position_id = queued["position_id"]

    closed = demo_account.close_simulated_position(
        position_id, 1.12, "TARGET_REFERENCE_REACHED"
    )

    assert closed["status"] == "closed"
    assert closed["learning_sync"]["status"] == "recorded"
    summary = learning.get_learning_summary()
    assert summary["demo_learning"]["observations"] == 1
    assert summary["demo_learning"]["wins"] == 1



def test_quick_demo_queue_opens_and_maps_position_atomically_to_session(tmp_path, monkeypatch):
    from app.db import database
    from app.services import quick_trading

    shared_db = tmp_path / "quick-demo-queue.db"
    monkeypatch.setattr(database, "DATABASE_PATH", shared_db)
    monkeypatch.setattr(demo_account, "DATABASE_PATH", shared_db)
    monkeypatch.setattr(demo_pending_queue, "DATABASE_PATH", shared_db)
    monkeypatch.setattr(demo_pending_queue, "autonomous_demo_allowed", lambda: True)
    monkeypatch.setattr(
        demo_pending_queue, "assess_demo_position",
        lambda **_kwargs: {"approved": True, "reason": "Session integration approval."},
    )
    monkeypatch.setattr(
        "app.services.demo_sizing_profile.get_profile",
        lambda _account_id: (_ for _ in ()).throw(ValueError("No sizing profile configured.")),
    )
    monkeypatch.setattr(demo_pending_queue, "record_activity", lambda **_kwargs: None)

    account = demo_account.create_demo_account(
        name="Quick Demo Queue Integration",
        starting_balance=10_000,
        leverage_ceiling=10,
    )
    session = quick_trading.start_quick_session(account["id"], 25)
    result = demo_pending_queue.submit_demo_request(
        account_id=account["id"],
        symbol="EURUSD",
        direction="BUY",
        quantity=100,
        entry_price=1.1,
        stop_loss=1.09,
        target_price=1.12,
        leverage=10,
        setup_id="setup-quick-1",
        quick_session_id=session["id"],
    )

    assert result["status"] == "PROCESSED"
    with demo_account.connect() as db:
        mapping = db.execute(
            """SELECT session_id, position_id, account_id, setup_id
               FROM kitt_quick_demo_positions WHERE position_id = ?""",
            (result["position_id"],),
        ).fetchone()
    assert tuple(mapping) == (
        session["id"], result["position_id"], account["id"], "setup-quick-1",
    )


def test_quick_demo_queue_rejects_session_account_mismatch(tmp_path, monkeypatch):
    from app.db import database
    from app.services import quick_trading

    shared_db = tmp_path / "quick-demo-mismatch.db"
    monkeypatch.setattr(database, "DATABASE_PATH", shared_db)
    monkeypatch.setattr(demo_account, "DATABASE_PATH", shared_db)
    monkeypatch.setattr(demo_pending_queue, "DATABASE_PATH", shared_db)
    monkeypatch.setattr(demo_pending_queue, "autonomous_demo_allowed", lambda: True)
    monkeypatch.setattr(
        demo_pending_queue, "assess_demo_position",
        lambda **_kwargs: {"approved": True, "reason": "Test approval."},
    )
    monkeypatch.setattr(
        "app.services.demo_sizing_profile.get_profile",
        lambda _account_id: (_ for _ in ()).throw(ValueError("No sizing profile.")),
    )
    monkeypatch.setattr(demo_pending_queue, "record_activity", lambda **_kwargs: None)

    account_a = demo_account.create_demo_account(
        name="Quick Demo Account A", starting_balance=10_000, leverage_ceiling=10,
    )
    session = quick_trading.start_quick_session(account_a["id"], 25)
    with demo_account.connect() as db:
        db.execute(
            "UPDATE quick_trading_sessions SET account_id = ? WHERE id = ?",
            ("another-account", session["id"]),
        )
    with pytest.raises(ValueError, match="do not match"):
        demo_account.open_simulated_position(
            account_id=account_a["id"],
            symbol="EURUSD",
            direction="BUY",
            quantity=100,
            entry_price=1.1,
            leverage=10,
            stop_loss=1.09,
            quick_session_id=session["id"],
            setup_id="setup-mismatch",
        )



def test_research_setup_executes_as_broker_lots_with_contract_aware_pnl(
    tmp_path, monkeypatch
):
    from app.services import demo_risk, demo_sizing_profile, setup_engine

    shared_db = tmp_path / "contract-aware-demo.db"
    monkeypatch.setattr(demo_account, "DATABASE_PATH", shared_db)
    monkeypatch.setattr(demo_pending_queue, "DATABASE_PATH", shared_db)
    monkeypatch.setattr(demo_pending_queue, "autonomous_demo_allowed", lambda: True)
    monkeypatch.setattr(demo_pending_queue, "record_activity", lambda **_kwargs: None)
    monkeypatch.setattr(
        demo_sizing_profile, "get_profile",
        lambda _account_id: (_ for _ in ()).throw(ValueError("No saved sizing profile.")),
    )
    monkeypatch.setattr(
        demo_account, "resolve_demo_contract_size",
        lambda symbol: (100_000.0, "TEST_BROKER_METADATA"),
    )
    monkeypatch.setattr(
        demo_risk, "resolve_demo_contract_size",
        lambda symbol: (100_000.0, "TEST_BROKER_METADATA"),
    )

    account = demo_account.create_demo_account(
        name="Contract Aware Demo",
        starting_balance=10_000,
        leverage_ceiling=100,
    )
    setup = {
        "id": "contract-aware-setup",
        "status": "PENDING",
        "symbol": "EURUSD",
        "direction": "BUY",
        "entry_price": 1.10000,
        "stop_loss": 1.09000,
        "target_1": 1.12000,
    }
    monkeypatch.setattr(setup_engine, "get_setup", lambda _setup_id: setup)

    result = demo_pending_queue.submit_demo_setup(
        setup_id=setup["id"],
        quantity=0.01,
        leverage=10,
        account_id=account["id"],
    )

    assert result["status"] == "PROCESSED"
    assert result["risk_assessment"]["metrics"]["quantity_unit"] == "LOTS"
    assert result["risk_assessment"]["metrics"]["contract_size"] == 100_000.0
    assert result["risk_assessment"]["metrics"]["estimated_stop_exposure"] == pytest.approx(10.0)

    position = demo_account.list_demo_positions(account["id"], "OPEN")[0]
    assert position["quantity"] == pytest.approx(0.01)
    assert position["quantity_unit"] == "LOTS"
    assert position["contract_size"] == pytest.approx(100_000.0)
    assert position["contract_size_source"] == "TEST_BROKER_METADATA"
    assert position["margin_used"] == pytest.approx(110.0)

    marked = demo_account.mark_simulated_position(position["id"], 1.10100)
    assert marked["unrealised_pnl"] == pytest.approx(10.0)

    closed = demo_account.close_simulated_position(position["id"], 1.10200)
    assert closed["realised_pnl"] == pytest.approx(20.0)
    assert closed["new_balance"] == pytest.approx(10_020.0)


def test_legacy_demo_queue_rows_default_to_unit_quantity(tmp_path, monkeypatch):
    import sqlite3

    path = tmp_path / "legacy-demo-queue.db"
    monkeypatch.setattr(demo_pending_queue, "DATABASE_PATH", path)
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE kitt_demo_queue (
            id TEXT PRIMARY KEY, account_id TEXT NOT NULL, symbol TEXT NOT NULL,
            direction TEXT NOT NULL, quantity REAL NOT NULL, entry_price REAL NOT NULL,
            stop_loss REAL NOT NULL, target_price REAL, leverage INTEGER NOT NULL,
            status TEXT NOT NULL, rejection_reason TEXT, position_id TEXT,
            request_data TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        )""")
        db.execute("""INSERT INTO kitt_demo_queue (
            id, account_id, symbol, direction, quantity, entry_price, stop_loss,
            target_price, leverage, status, request_data, created_at, updated_at
        ) VALUES ('legacy-queue-1', 'demo-1', 'EURUSD', 'BUY', 1000, 1.1, 1.09,
                  1.12, 10, 'PROCESSED', '{}', '2026-12-11T10:00:00+00:00',
                  '2026-12-11T10:00:00+00:00')""")

    demo_pending_queue.initialise_queue_schema()
    with sqlite3.connect(path) as db:
        row = db.execute(
            "SELECT quantity_unit FROM kitt_demo_queue WHERE id = 'legacy-queue-1'"
        ).fetchone()
    assert row[0] == "UNITS"

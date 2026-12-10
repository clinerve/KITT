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

from datetime import datetime, timezone

from app.services import (
    demo_account,
    demo_pending_queue,
    demo_position_monitor,
    demo_sizing_profile,
    market_data,
    setup_engine,
    setup_lifecycle,
)


def test_profiled_research_setup_keeps_account_and_limits_through_monitoring(
    tmp_path, monkeypatch
):
    database = tmp_path / "kitt-profiled-demo.db"
    monkeypatch.setattr(demo_account, "DATABASE_PATH", database)
    monkeypatch.setattr(demo_pending_queue, "DATABASE_PATH", database)
    monkeypatch.setattr(demo_sizing_profile, "DATABASE_PATH", database)
    monkeypatch.setattr(demo_pending_queue, "autonomous_demo_allowed", lambda: True)
    monkeypatch.setattr(demo_pending_queue, "record_activity", lambda **_kwargs: None)
    monkeypatch.setattr(demo_position_monitor, "record_activity", lambda **_kwargs: None)

    account = demo_account.create_demo_account(
        name="Profiled Research Integration",
        starting_balance=10_000,
        leverage_ceiling=5,
    )
    demo_sizing_profile.save_profile(
        account_id=account["id"],
        quantity=0.01,
        leverage=2,
        max_concurrent_positions=1,
        max_setups_per_cycle=3,
        enabled=True,
    )

    setup = {
        "id": "profiled-research-setup",
        "status": "PENDING",
        "symbol": "EURUSD",
        "direction": "BUY",
        "entry_price": 1.1000,
        "stop_loss": 1.0900,
        "target_1": 1.1200,
    }
    monkeypatch.setattr(setup_engine, "get_setup", lambda _setup_id: setup)
    lifecycle_events = []
    monkeypatch.setattr(
        setup_lifecycle,
        "transition_setup",
        lambda *args: lifecycle_events.append(args) or {"status": "ACTIVE"},
    )

    dispatched = demo_pending_queue.submit_demo_setup(
        setup_id=setup["id"],
        quantity=0.5,
        leverage=5,
        account_id=account["id"],
    )

    assert dispatched["status"] == "PROCESSED", dispatched
    position = demo_account.list_demo_positions(account["id"], "OPEN")[0]
    assert position["id"] == dispatched["position_id"]
    assert position["account_id"] == account["id"]
    assert position["quantity"] == 0.01
    assert position["quantity_unit"] == "LOTS"
    assert position["leverage"] == 2
    assert lifecycle_events[0][0] == setup["id"]
    assert lifecycle_events[0][1] == "ACTIVE"

    candle_timestamp = datetime.now(timezone.utc).isoformat()
    monkeypatch.setattr(
        market_data,
        "get_market_data",
        lambda _symbol, _timeframe, _limit, source=None: [{
            "timestamp": candle_timestamp,
            "close": 1.1150,
        }],
    )
    monkeypatch.setattr(
        setup_engine,
        "market_data_freshness",
        lambda _timestamp, _timeframe: {
            "status": "fresh",
            "age_seconds": 0,
        },
    )

    monitored = demo_position_monitor.monitor_current_demo_account_positions(source="mt5_bridge:headway:6475712")

    assert monitored["status"] == "monitored"
    assert monitored["account_id"] == account["id"]
    assert monitored["price_basis"] == "FRESH_STORED_M1_CANDLE_CLOSE"
    assert monitored["broker_orders_enabled"] is False
    assert monitored["results"][0]["status"] == "MARKED"

    marked = demo_account.list_demo_positions(account["id"], "OPEN")[0]
    assert marked["id"] == dispatched["position_id"]
    assert marked["current_price"] == 1.1150
    assert marked["unrealised_pnl"] > 0

    metrics = demo_account.account_metrics(account["id"])
    assert metrics["account_id"] == account["id"]
    assert metrics["open_positions"] == 1
    assert metrics["unrealised_pnl"] > 0

import pytest

from app.services import demo_pending_queue as queue


@pytest.fixture
def queue_database(tmp_path, monkeypatch):
    monkeypatch.setattr(queue, "DATABASE_PATH", tmp_path / "demo-queue.db")
    queue.initialise_queue_schema()
    return tmp_path / "demo-queue.db"


def test_queue_rejects_non_finite_values(queue_database):
    with pytest.raises(ValueError, match="finite and positive"):
        queue.submit_demo_request(
            account_id="demo-1", symbol="EURUSD", direction="BUY",
            quantity=float("nan"), entry_price=1.1, stop_loss=1.09, leverage=2,
        )


def test_queue_rejects_invalid_buy_stop_geometry(queue_database):
    with pytest.raises(ValueError, match="BUY stop-loss"):
        queue.submit_demo_request(
            account_id="demo-1", symbol="EURUSD", direction="BUY",
            quantity=1, entry_price=1.1, stop_loss=1.11, leverage=2,
        )


def test_queue_rejects_invalid_sell_target_geometry(queue_database):
    with pytest.raises(ValueError, match="SELL target"):
        queue.submit_demo_request(
            account_id="demo-1", symbol="EURUSD", direction="SELL",
            quantity=1, entry_price=1.1, stop_loss=1.11,
            target_price=1.12, leverage=2,
        )


def test_setup_dispatch_requires_pending_setup(monkeypatch):
    from app.services import setup_engine
    monkeypatch.setattr(setup_engine, "get_setup", lambda _id: {
        "id": "setup-1", "status": "WAIT"
    })
    with pytest.raises(ValueError, match="PENDING"):
        queue.submit_demo_setup("setup-1", quantity=1, leverage=2)



def test_setup_id_is_idempotent_in_demo_queue(queue_database, monkeypatch):
    monkeypatch.setattr(queue, "autonomous_demo_allowed", lambda: False)
    monkeypatch.setattr(queue, "record_activity", lambda **_kwargs: None)
    first = queue.submit_demo_request(
        account_id="demo-1", symbol="EURUSD", direction="BUY",
        quantity=1, entry_price=1.1, stop_loss=1.09, leverage=2,
        target_price=1.12, setup_id="setup-unique-1",
    )
    second = queue.submit_demo_request(
        account_id="demo-1", symbol="EURUSD", direction="BUY",
        quantity=1, entry_price=1.1, stop_loss=1.09, leverage=2,
        target_price=1.12, setup_id="setup-unique-1",
    )
    assert first["status"] == "REJECTED"
    assert second["duplicate"] is True
    assert second["id"] == first["id"]
    assert len(queue.list_queue("demo-1")) == 1



def test_setup_dispatch_maps_only_approved_setup_fields(monkeypatch):
    from app.services import demo_account, setup_engine

    setup = {
        "id": "setup-2",
        "status": "PENDING",
        "symbol": "EURUSD",
        "direction": "BUY",
        "entry_price": 1.1,
        "stop_loss": 1.09,
        "target_1": 1.12,
    }
    monkeypatch.setattr(setup_engine, "get_setup", lambda _id: setup)
    monkeypatch.setattr(queue, "autonomous_demo_allowed", lambda: True)
    monkeypatch.setattr(demo_account, "get_account", lambda _id=None: {
        "id": "demo-account", "enabled": 1
    })
    captured = {}
    monkeypatch.setattr(
        queue, "submit_demo_request",
        lambda **kwargs: captured.update(kwargs) or {"status": "RECEIVED"},
    )

    result = queue.submit_demo_setup(
        "setup-2", quantity=0.01, leverage=1
    )

    assert result["status"] == "RECEIVED"
    assert captured["account_id"] == "demo-account"
    assert captured["entry_price"] == 1.1
    assert captured["stop_loss"] == 1.09
    assert captured["target_price"] == 1.12
    assert captured["setup_id"] == "setup-2"
    assert captured["quantity_unit"] == "LOTS"



def test_setup_dispatch_does_not_consume_setup_when_demo_mode_is_disabled(monkeypatch):
    from app.services import setup_engine

    monkeypatch.setattr(setup_engine, "get_setup", lambda _id: {
        "id": "setup-3", "status": "PENDING"
    })
    monkeypatch.setattr(queue, "autonomous_demo_allowed", lambda: False)

    with pytest.raises(ValueError, match="permission is disabled"):
        queue.submit_demo_setup("setup-3", quantity=0.01, leverage=1)



def test_batch_dispatch_attempts_each_pending_setup_independently(monkeypatch):
    monkeypatch.setattr(queue, "autonomous_demo_allowed", lambda: True)
    from app.services import setup_engine
    monkeypatch.setattr(setup_engine, "list_setups", lambda **_kwargs: [
        {"id": "setup-a"}, {"id": "setup-b"}, {"id": "setup-c"}
    ])
    calls = []
    def dispatch(**kwargs):
        calls.append(kwargs["setup_id"])
        if kwargs["setup_id"] == "setup-b":
            return {"status": "REJECTED"}
        return {"status": "PROCESSED"}
    monkeypatch.setattr(queue, "submit_demo_setup", dispatch)

    result = queue.dispatch_pending_setups(
        quantity=0.01, leverage=1, limit=10
    )

    assert calls == ["setup-a", "setup-b", "setup-c"]
    assert result["considered"] == 3
    assert result["processed"] == 2
    assert result["rejected"] == 1
    assert result["broker_orders_enabled"] is False


def test_batch_dispatch_requires_autonomous_demo_permission(monkeypatch):
    monkeypatch.setattr(queue, "autonomous_demo_allowed", lambda: False)
    with pytest.raises(ValueError, match="permission is disabled"):
        queue.dispatch_pending_setups(quantity=0.01, leverage=1)



def test_successful_demo_dispatch_activates_setup_lifecycle(queue_database, monkeypatch):
    monkeypatch.setattr(queue, "autonomous_demo_allowed", lambda: True)
    monkeypatch.setattr(queue, "assess_demo_position", lambda **_kwargs: {
        "approved": True, "reason": "All demo risk checks passed."
    })
    monkeypatch.setattr(queue, "open_simulated_position", lambda **_kwargs: {
        "position_id": "virtual-position-1"
    })
    monkeypatch.setattr(queue, "record_activity", lambda **_kwargs: None)
    transitions = []
    from app.services import setup_lifecycle
    monkeypatch.setattr(
        setup_lifecycle, "transition_setup",
        lambda *args: transitions.append(args) or {"status": "ACTIVE"},
    )

    result = queue.submit_demo_request(
        account_id="demo-1", symbol="EURUSD", direction="BUY",
        quantity=1, entry_price=1.1, stop_loss=1.09, leverage=1,
        target_price=1.12, setup_id="setup-lifecycle-1",
    )

    assert result["status"] == "PROCESSED"
    assert transitions == [(
        "setup-lifecycle-1",
        "ACTIVE",
        "A virtual demo position was opened for this research setup.",
    )]



def test_rejected_setup_attempt_can_be_retried_without_erasing_audit(queue_database, monkeypatch):
    monkeypatch.setattr(queue, "autonomous_demo_allowed", lambda: False)
    monkeypatch.setattr(queue, "record_activity", lambda **_kwargs: None)

    first = queue.submit_demo_request(
        account_id="demo-1", symbol="EURUSD", direction="BUY",
        quantity=1, entry_price=1.1, stop_loss=1.09, leverage=1,
        setup_id="setup-retry-1",
    )
    assert first["status"] == "REJECTED"

    duplicate = queue.submit_demo_request(
        account_id="demo-1", symbol="EURUSD", direction="BUY",
        quantity=1, entry_price=1.1, stop_loss=1.09, leverage=1,
        setup_id="setup-retry-1",
    )
    assert duplicate["duplicate"] is True
    assert duplicate["attempt"] == 1

    retried = queue.submit_demo_request(
        account_id="demo-1", symbol="EURUSD", direction="BUY",
        quantity=1, entry_price=1.1, stop_loss=1.09, leverage=1,
        setup_id="setup-retry-1", retry_rejected=True,
    )
    assert retried["status"] == "REJECTED"
    assert len(queue.list_queue("demo-1")) == 2
    assert [row["attempt"] for row in queue.list_queue("demo-1")] == [2, 1]


def test_retry_requires_previous_rejection(queue_database):
    with pytest.raises(ValueError, match="already submitted"):
        queue.submit_demo_request(
            account_id="demo-1", symbol="EURUSD", direction="BUY",
            quantity=1, entry_price=1.1, stop_loss=1.09, leverage=1,
            setup_id="setup-no-retry", retry_rejected=True,
        )



def test_retry_without_previous_attempt_is_rejected(queue_database):
    with pytest.raises(ValueError, match="previous REJECTED"):
        queue.submit_demo_request(
            account_id="demo-1", symbol="EURUSD", direction="BUY",
            quantity=1, entry_price=1.1, stop_loss=1.09, leverage=1,
            setup_id="setup-no-retry", retry_rejected=True,
        )



def test_account_environments_share_intelligence_but_keep_live_disconnected():
    from app.services.trading_control import list_account_environments

    result = list_account_environments()
    environments = {item["id"]: item for item in result["environments"]}

    assert result["shared_intelligence"] is True
    assert result["account_data_isolated"] is True
    assert environments["DEMO"]["available"] is True
    assert environments["LIVE"]["available"] is True
    assert environments["LIVE"]["selectable"] is True
    assert environments["LIVE"]["trading_capability_enabled"] is False
    assert environments["LIVE"]["execution_ready"] is False
    assert environments["LIVE"]["connection_status"] == "TELEMETRY_ONLY"
    assert environments["LIVE"]["broker_orders_enabled"] is False
    assert environments["DEMO_LIVE"]["account_type"] == "BROKER_DEMO_ACCOUNT"
    assert environments["DEMO_LIVE"]["trading_capability_enabled"] is True
    assert environments["DEMO_LIVE"]["broker_orders_enabled"] is False



def test_enabled_profile_caps_setups_considered_per_cycle(monkeypatch):
    from app.services import demo_sizing_profile, setup_engine
    monkeypatch.setattr(queue, "autonomous_demo_allowed", lambda: True)
    monkeypatch.setattr(demo_sizing_profile, "get_profile", lambda _id: {
        "enabled": True, "max_setups_per_cycle": 2,
    })
    observed = {}
    monkeypatch.setattr(setup_engine, "list_setups", lambda **kwargs:
        observed.update(kwargs) or [])
    result = queue.dispatch_pending_setups(
        quantity=0.01, leverage=1, account_id="demo-cap", limit=10
    )
    assert observed["limit"] == 2
    assert result["considered"] == 0



def test_process_request_passes_profile_position_cap_to_atomic_open(monkeypatch):
    from app.services import demo_sizing_profile

    monkeypatch.setattr(queue, "autonomous_demo_allowed", lambda: True)
    monkeypatch.setattr(queue, "_claim_request", lambda _id: {
        "id": "request-cap",
        "status": "PROCESSING",
        "account_id": "demo-cap",
        "symbol": "EURUSD",
        "direction": "BUY",
        "quantity": 0.01,
        "quantity_unit": "LOTS",
        "entry_price": 1.1,
        "stop_loss": 1.09,
        "target_price": 1.12,
        "leverage": 1,
        "setup_id": None,
    })
    monkeypatch.setattr(demo_sizing_profile, "get_profile", lambda _id: {
        "enabled": True,
        "quantity": 0.01,
        "leverage": 1,
        "max_concurrent_positions": 2,
    })
    monkeypatch.setattr(queue, "assess_demo_position", lambda **_kwargs: {
        "approved": True, "reason": "ok",
    })
    captured = {}
    monkeypatch.setattr(queue, "open_simulated_position", lambda **kwargs:
        captured.update(kwargs) or {"position_id": "position-cap"})
    monkeypatch.setattr(queue, "update_queue_status", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(queue, "record_activity", lambda **_kwargs: None)

    result = queue.process_demo_request("request-cap")
    assert result["status"] == "PROCESSED"
    assert captured["max_open_positions"] == 2
    assert captured["quantity_unit"] == "LOTS"



def test_enabled_demo_profile_overrides_manual_dispatch_values(monkeypatch):
    from app.services import demo_account, demo_sizing_profile, setup_engine

    setup = {
        "id": "setup-profile",
        "status": "PENDING",
        "symbol": "XAUUSD",
        "direction": "SELL",
        "entry_price": 2650.0,
        "stop_loss": 2660.0,
        "target_1": 2630.0,
    }
    monkeypatch.setattr(setup_engine, "get_setup", lambda _id: setup)
    monkeypatch.setattr(queue, "autonomous_demo_allowed", lambda: True)
    monkeypatch.setattr(demo_account, "get_account", lambda _id=None: {
        "id": "demo-profile", "enabled": 1, "leverage_ceiling": 5,
    })
    monkeypatch.setattr(demo_sizing_profile, "get_profile", lambda _id: {
        "enabled": True, "quantity": 0.05, "leverage": 3,
    })
    captured = {}
    monkeypatch.setattr(
        queue,
        "submit_demo_request",
        lambda **kwargs: captured.update(kwargs) or {"status": "RECEIVED"},
    )

    result = queue.submit_demo_setup(
        "setup-profile", quantity=0.01, leverage=1
    )

    assert result["status"] == "RECEIVED"
    assert captured["account_id"] == "demo-profile"
    assert captured["quantity"] == 0.05
    assert captured["leverage"] == 3
    assert captured["symbol"] == "XAUUSD"



def test_automatic_setup_dispatch_requires_explicit_demo_controls(monkeypatch):
    from app.services import demo_account, demo_sizing_profile

    setup = {"id": "setup-auto-1", "status": "PENDING"}
    monkeypatch.setattr(queue, "autonomous_demo_allowed", lambda: False)
    assert queue.dispatch_research_setup_to_demo_if_enabled(setup)["status"] == "permission_disabled"

    monkeypatch.setattr(queue, "autonomous_demo_allowed", lambda: True)
    monkeypatch.setattr(demo_account, "get_account", lambda: None)
    assert queue.dispatch_research_setup_to_demo_if_enabled(setup)["status"] == "no_active_demo_account"

    monkeypatch.setattr(demo_account, "get_account", lambda: {"id": "demo-1", "enabled": 1})
    monkeypatch.setattr(demo_sizing_profile, "get_profile", lambda _id: {"enabled": False})
    assert queue.dispatch_research_setup_to_demo_if_enabled(setup)["status"] == "sizing_profile_disabled"


def test_automatic_setup_dispatch_uses_only_enabled_profile_values(monkeypatch):
    from app.services import demo_account, demo_sizing_profile

    monkeypatch.setattr(queue, "autonomous_demo_allowed", lambda: True)
    monkeypatch.setattr(demo_account, "get_account", lambda: {"id": "demo-1", "enabled": 1})
    monkeypatch.setattr(demo_sizing_profile, "get_profile", lambda _id: {
        "enabled": True, "quantity": 0.02, "leverage": 2
    })
    captured = {}
    monkeypatch.setattr(queue, "submit_demo_setup", lambda **kwargs:
        captured.update(kwargs) or {"status": "PROCESSED"})
    result = queue.dispatch_research_setup_to_demo_if_enabled({
        "id": "setup-auto-2", "status": "PENDING"
    })
    assert result["status"] == "dispatched"
    assert captured == {
        "setup_id": "setup-auto-2", "quantity": 0.02,
        "leverage": 2, "account_id": "demo-1", "quick_session_id": None,
        "expected_source": None
    }
    assert result["broker_orders_enabled"] is False


def test_automatic_setup_dispatch_ignores_non_pending_setups():
    result = queue.dispatch_research_setup_to_demo_if_enabled({
        "id": "setup-auto-3", "status": "WAIT"
    })
    assert result["status"] == "skipped"



def test_autonomous_dispatch_binds_new_virtual_demo_position_to_active_quick_session(monkeypatch):
    from app.services import demo_account, demo_sizing_profile, quick_demo_runtime, quick_trading

    account = {"id": "demo-1", "enabled": 1}
    session = {
        "id": "quick-1", "account_id": "demo-1", "status": "RUNNING",
        "execution_mode": "VIRTUAL_DEMO",
    }
    captured = {}
    monkeypatch.setattr(queue, "autonomous_demo_allowed", lambda: True)
    monkeypatch.setattr(demo_account, "get_account", lambda account_id=None: account)
    monkeypatch.setattr(demo_sizing_profile, "get_profile", lambda account_id: {
        "enabled": True, "quantity": 0.1, "leverage": 10,
    })
    monkeypatch.setattr(quick_trading, "get_active_quick_session", lambda account_id: session)
    monkeypatch.setattr(
        quick_demo_runtime, "quick_demo_session_feed_ready",
        lambda session_id, source: (True, {}),
    )

    def submit(**kwargs):
        captured.update(kwargs)
        return {"status": "PROCESSED", "position_id": "virtual-position-1"}

    monkeypatch.setattr(queue, "submit_demo_setup", submit)
    result = queue.dispatch_research_setup_to_demo_if_enabled({
        "id": "setup-1", "status": "PENDING",
        "source": "mt5_bridge:headway:6475712",
    }, source="mt5_bridge:headway:6475712")
    assert captured["quick_session_id"] == "quick-1"
    assert captured["expected_source"] == "mt5_bridge:headway:6475712"
    assert result["quick_session_id"] == "quick-1"
    assert result["execution_mode"] == "VIRTUAL_DEMO_ONLY"
    assert result["broker_orders_enabled"] is False


def test_autonomous_dispatch_stops_when_quick_session_is_closing(monkeypatch):
    from app.services import demo_account, demo_sizing_profile, quick_trading

    monkeypatch.setattr(queue, "autonomous_demo_allowed", lambda: True)
    monkeypatch.setattr(
        demo_account, "get_account",
        lambda account_id=None: {"id": "demo-1", "enabled": 1},
    )
    monkeypatch.setattr(
        quick_trading, "get_active_quick_session",
        lambda account_id: {
            "id": "quick-1", "account_id": "demo-1", "status": "CLOSING",
            "execution_mode": "VIRTUAL_DEMO",
        },
    )
    monkeypatch.setattr(
        demo_sizing_profile, "get_profile",
        lambda account_id: pytest.fail("A closing session must not load a sizing profile."),
    )
    monkeypatch.setattr(
        queue, "submit_demo_setup",
        lambda **kwargs: pytest.fail("A closing session must not dispatch a setup."),
    )
    result = queue.dispatch_research_setup_to_demo_if_enabled({
        "id": "setup-2", "status": "PENDING",
    })
    assert result["status"] == "quick_session_closing"
    assert result["broker_orders_enabled"] is False



def test_autonomous_dispatch_pauses_when_existing_quick_positions_have_stale_feed(monkeypatch):
    from app.services import demo_account, quick_demo_runtime, quick_trading

    monkeypatch.setattr(queue, "autonomous_demo_allowed", lambda: True)
    monkeypatch.setattr(
        demo_account, "get_account",
        lambda account_id=None: {"id": "demo-1", "enabled": 1},
    )
    monkeypatch.setattr(
        quick_trading, "get_active_quick_session",
        lambda account_id: {
            "id": "quick-1", "account_id": "demo-1", "status": "RUNNING",
            "execution_mode": "VIRTUAL_DEMO",
        },
    )
    monkeypatch.setattr(
        quick_demo_runtime, "quick_demo_session_feed_ready",
        lambda session_id, source: (False, {"EURUSD": {"status": "stale"}}),
    )
    monkeypatch.setattr(
        "app.services.demo_sizing_profile.get_profile",
        lambda account_id: pytest.fail("Sizing must not run while open positions are unmonitored."),
    )
    monkeypatch.setattr(
        queue, "submit_demo_setup",
        lambda **kwargs: pytest.fail("No new entry is allowed while session monitoring is blocked."),
    )

    result = queue.dispatch_research_setup_to_demo_if_enabled({
        "id": "setup-stale", "status": "PENDING",
        "source": "mt5_bridge:headway:6475712",
    }, source="mt5_bridge:headway:6475712")
    assert result["status"] == "session_positions_unmonitored"
    assert result["feeds"]["EURUSD"]["status"] == "stale"
    assert result["broker_orders_enabled"] is False



def test_quick_session_dispatch_revalidates_persisted_setup_source(monkeypatch):
    from app.services import setup_engine

    monkeypatch.setattr(setup_engine, "get_setup", lambda _id: {
        "id": "quick-source-setup", "status": "PENDING",
        "source": "mt5_bridge:exness:12345",
    })
    with pytest.raises(ValueError, match="source does not match"):
        queue.submit_demo_setup(
            "quick-source-setup",
            quantity=0.01,
            leverage=1,
            account_id="demo-1",
            quick_session_id="quick-1",
            expected_source="mt5_bridge:headway:6475712",
        )


def test_quick_session_dispatch_requires_enabled_demo_sizing_profile(monkeypatch):
    from app.services import demo_account, demo_sizing_profile, quick_trading, setup_engine

    monkeypatch.setattr(setup_engine, "get_setup", lambda _id: {
        "id": "quick-profile-setup", "status": "PENDING",
        "symbol": "EURUSD", "direction": "BUY",
        "entry_price": 1.1, "stop_loss": 1.09,
        "target_1": 1.12, "source": "mt5_bridge:headway:6475712",
    })
    monkeypatch.setattr(queue, "autonomous_demo_allowed", lambda: True)
    monkeypatch.setattr(demo_account, "get_account", lambda _id=None: {
        "id": "demo-1", "enabled": True,
    })
    monkeypatch.setattr(quick_trading, "get_quick_session", lambda _id: {
        "id": "quick-1", "account_id": "demo-1",
        "status": "RUNNING", "execution_mode": "VIRTUAL_DEMO",
    })
    monkeypatch.setattr(demo_sizing_profile, "get_profile", lambda _id: {
        "enabled": False, "quantity": 0.01, "leverage": 1,
    })
    monkeypatch.setattr(
        queue, "submit_demo_request",
        lambda **_kwargs: pytest.fail("Disabled Quick Demo sizing must not reach the queue."),
    )

    with pytest.raises(ValueError, match="enabled DEMO sizing profile"):
        queue.submit_demo_setup(
            "quick-profile-setup",
            quantity=0.01,
            leverage=1,
            account_id="demo-1",
            quick_session_id="quick-1",
            expected_source="mt5_bridge:headway:6475712",
        )



def test_quick_session_dispatch_does_not_infer_selected_source_from_setup(monkeypatch):
    from app.services import demo_account, quick_trading

    monkeypatch.setattr(queue, "autonomous_demo_allowed", lambda: True)
    monkeypatch.setattr(demo_account, "get_account", lambda _id=None: {
        "id": "demo-1", "enabled": True,
    })
    monkeypatch.setattr(quick_trading, "get_active_quick_session", lambda _id: {
        "id": "quick-1", "account_id": "demo-1",
        "status": "RUNNING", "execution_mode": "VIRTUAL_DEMO",
    })
    result = queue.dispatch_research_setup_to_demo_if_enabled({
        "id": "setup-no-source", "status": "PENDING",
        "source": "mt5_bridge:headway:6475712",
    })
    assert result["status"] == "market_source_mismatch"
    assert result["selected_source"] is None

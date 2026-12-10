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



def test_setup_dispatch_does_not_consume_setup_when_demo_mode_is_disabled(monkeypatch):
    from app.services import setup_engine

    monkeypatch.setattr(setup_engine, "get_setup", lambda _id: {
        "id": "setup-3", "status": "PENDING"
    })
    monkeypatch.setattr(queue, "autonomous_demo_allowed", lambda: False)

    with pytest.raises(ValueError, match="permission is disabled"):
        queue.submit_demo_setup("setup-3", quantity=0.01, leverage=1)

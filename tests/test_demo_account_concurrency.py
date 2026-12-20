from concurrent.futures import ThreadPoolExecutor

import pytest

from app.services import demo_account


def test_demo_account_concurrent_position_cap_is_enforced(tmp_path, monkeypatch):
    monkeypatch.setattr(
        demo_account,
        "DATABASE_PATH",
        tmp_path / "demo-concurrency.db",
    )
    demo_account.initialise_demo_schema()
    account = demo_account.create_demo_account(
        name="Concurrency Test",
        starting_balance=10_000,
        leverage_ceiling=2,
    )

    def attempt_open():
        try:
            demo_account.open_simulated_position(
                account_id=account["id"],
                symbol="EURUSD",
                direction="BUY",
                quantity=0.01,
                entry_price=1.1,
                leverage=1,
                stop_loss=1.09,
                target_price=1.12,
                max_open_positions=1,
            )
            return "opened"
        except ValueError as error:
            return str(error)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _index: attempt_open(), range(2)))

    assert results.count("opened") == 1
    assert sum("concurrent-position limit" in str(item) for item in results) == 1
    positions = demo_account.list_demo_positions(account["id"], "OPEN")
    assert len(positions) == 1


def test_demo_position_open_rejects_invalid_concurrent_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(
        demo_account,
        "DATABASE_PATH",
        tmp_path / "demo-invalid-limit.db",
    )
    demo_account.initialise_demo_schema()
    account = demo_account.create_demo_account(
        name="Invalid Limit Test",
        starting_balance=10_000,
        leverage_ceiling=2,
    )

    with pytest.raises(ValueError, match="positive integer"):
        demo_account.open_simulated_position(
            account_id=account["id"],
            symbol="EURUSD",
            direction="BUY",
            quantity=0.01,
            entry_price=1.1,
            leverage=1,
            stop_loss=1.09,
            max_open_positions=True,
        )



def test_demo_aggregate_risk_cap_is_atomic_under_concurrent_entries(tmp_path, monkeypatch):
    monkeypatch.setattr(
        demo_account,
        "DATABASE_PATH",
        tmp_path / "demo-aggregate-risk.db",
    )
    demo_account.initialise_demo_schema()
    account = demo_account.create_demo_account(
        name="Aggregate Risk Concurrency",
        starting_balance=10_000,
        leverage_ceiling=10,
        max_position_risk_percent=0.25,
    )

    def attempt_open():
        try:
            demo_account.open_simulated_position(
                account_id=account["id"],
                symbol="EURUSD",
                direction="BUY",
                quantity=2_500,
                entry_price=1.1,
                leverage=10,
                stop_loss=1.09,
                target_price=1.12,
            )
            return "opened"
        except ValueError as error:
            return str(error)

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda _index: attempt_open(), range(3)))

    assert results.count("opened") == 2
    assert sum("aggregate open stop exposure" in str(item) for item in results) == 1
    metrics = demo_account.account_metrics(account["id"])
    assert metrics["open_risk_r"] == pytest.approx(2.0)
    assert metrics["open_positions"] == 2

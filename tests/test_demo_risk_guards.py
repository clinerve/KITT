import pytest
from pydantic import ValidationError

from app.api.demo_routes import CreateAccountRequest, OpenPositionRequest
from app.api.control_routes import (
    DemoBatchDispatchRequest,
    DemoQueueRequest,
    DemoSetupDispatchRequest,
    DemoSizingProfileRequest,
)
from app.services import demo_account, demo_sizing_profile


@pytest.fixture
def demo_db(tmp_path, monkeypatch):
    monkeypatch.setattr(demo_account, "DATABASE_PATH", tmp_path / "demo-risk.db")
    demo_account.initialise_demo_schema()
    return demo_account.create_demo_account(
        "Risk Guard Demo",
        10_000,
        leverage_ceiling=1000,
        max_position_risk_percent=0.25,
        max_drawdown_percent=10.0,
    )


def _open_small_position(account_id):
    return demo_account.open_simulated_position(
        account_id=account_id,
        symbol="EURUSD",
        direction="BUY",
        quantity=1_000,
        entry_price=1.1,
        leverage=1,
        stop_loss=1.075,
        target_price=1.2,
    )


def test_demo_daily_loss_guard_blocks_new_entries_at_three_r(demo_db):
    position = _open_small_position(demo_db["id"])
    closed = demo_account.close_simulated_position(
        position["position_id"], close_price=0.8, reason="TEST_DAILY_LOSS"
    )
    assert closed["realised_pnl"] == pytest.approx(-300.0)

    metrics = demo_account.account_metrics(demo_db["id"])
    assert metrics["daily_loss_r"] >= 3.0
    assert metrics["daily_loss_limit_r"] == 3.0

    with pytest.raises(ValueError, match="daily loss limit of 3R"):
        _open_small_position(demo_db["id"])


def test_demo_drawdown_guard_tracks_peak_equity_and_blocks_entries(demo_db):
    initial = demo_account.account_metrics(demo_db["id"])
    assert initial["peak_equity"] == pytest.approx(10_000.0)

    with demo_account.connect() as db:
        db.execute(
            "UPDATE kitt_demo_accounts SET balance=8900, equity=8900 WHERE id=?",
            (demo_db["id"],),
        )

    metrics = demo_account.account_metrics(demo_db["id"])
    assert metrics["peak_equity"] == pytest.approx(10_000.0)
    assert metrics["drawdown_percent"] == pytest.approx(11.0)

    with pytest.raises(ValueError, match="maximum-equity-drawdown"):
        _open_small_position(demo_db["id"])


def test_demo_mark_updates_peak_equity_for_intraday_high_water_mark(demo_db):
    position = demo_account.open_simulated_position(
        account_id=demo_db["id"], symbol="EURUSD", direction="BUY",
        quantity=10_000, entry_price=1.1, leverage=10, stop_loss=1.0975,
        target_price=1.2,
    )
    demo_account.mark_simulated_position(position["position_id"], 1.2)
    high = demo_account.account_metrics(demo_db["id"])
    assert high["peak_equity"] == pytest.approx(11_000.0)

    demo_account.mark_simulated_position(position["position_id"], 1.1)
    lower = demo_account.account_metrics(demo_db["id"])
    assert lower["peak_equity"] == pytest.approx(11_000.0)
    assert lower["drawdown_percent"] == pytest.approx(round(1_000 / 11_000 * 100, 4))


def test_demo_aggregate_open_stop_risk_is_capped_at_two_r(demo_db):
    account_id = demo_db["id"]
    first = _open_small_position(account_id)
    second = _open_small_position(account_id)

    metrics = demo_account.account_metrics(account_id)
    assert metrics["open_risk_r"] == pytest.approx(2.0)
    assert len(demo_account.list_demo_positions(account_id, "OPEN")) == 2

    with pytest.raises(ValueError, match="aggregate open stop exposure"):
        _open_small_position(account_id)



def test_virtual_demo_accepts_1_to_1000_leverage_with_risk_below_quarter_percent(demo_db):
    account = demo_account.get_account(demo_db["id"])
    assert account["leverage_ceiling"] == 1000
    assert account["max_position_risk_percent"] == pytest.approx(0.25)

    position = demo_account.open_simulated_position(
        account_id=demo_db["id"],
        symbol="XAUUSD",
        direction="BUY",
        quantity=1,
        quantity_unit="UNITS",
        entry_price=2000.0,
        leverage=1000,
        stop_loss=1999.75,
        target_price=2001.0,
    )
    assert position["position"]["leverage"] == 1000


def test_virtual_demo_rejects_risk_setting_above_quarter_percent(tmp_path, monkeypatch):
    monkeypatch.setattr(demo_account, "DATABASE_PATH", tmp_path / "demo-risk-limit.db")
    with pytest.raises(ValueError, match="0.1% and 0.25%"):
        demo_account.create_demo_account(
            "Unsafe Risk Demo", 10_000, leverage_ceiling=1000,
            max_position_risk_percent=0.26,
        )



def test_virtual_demo_account_creation_and_all_sizing_routes_accept_1_to_1000():
    account = CreateAccountRequest(starting_balance=10_000)
    assert account.leverage_ceiling == 1000
    assert account.max_position_risk_percent == pytest.approx(0.25)

    position = OpenPositionRequest(
        symbol="XAUUSD", direction="BUY", quantity=1,
        entry_price=2000, leverage=1000, stop_loss=1999.75,
    )
    assert position.leverage == 1000

    queue_request = DemoQueueRequest(
        account_id="demo", symbol="XAUUSD", direction="BUY",
        quantity=1, entry_price=2000, stop_loss=1999.75, leverage=1000,
    )
    setup_request = DemoSetupDispatchRequest(quantity=0.01, leverage=1000)
    batch_request = DemoBatchDispatchRequest(quantity=0.01, leverage=1000)
    sizing_request = DemoSizingProfileRequest(
        account_id="demo", quantity=0.01, leverage=1000,
    )
    assert queue_request.leverage == setup_request.leverage == batch_request.leverage == sizing_request.leverage == 1000


def test_virtual_demo_api_rejects_risk_above_quarter_percent():
    with pytest.raises(ValidationError):
        CreateAccountRequest(
            starting_balance=10_000,
            max_position_risk_percent=0.26,
        )


def test_existing_virtual_demo_account_risk_is_migrated_to_quarter_percent(demo_db):
    with demo_account.connect() as db:
        db.execute(
            "UPDATE kitt_demo_accounts SET max_position_risk_percent=1.0 WHERE id=?",
            (demo_db["id"],),
        )
    account = demo_account.get_account(demo_db["id"])
    assert account["max_position_risk_percent"] == pytest.approx(0.25)



def test_virtual_demo_sizing_profile_accepts_account_ceiling_1_to_1000(demo_db, monkeypatch):
    monkeypatch.setattr(
        demo_sizing_profile,
        "DATABASE_PATH",
        demo_account.DATABASE_PATH,
    )
    profile = demo_sizing_profile.save_profile(
        account_id=demo_db["id"],
        quantity=0.01,
        leverage=1000,
        max_concurrent_positions=1,
        max_setups_per_cycle=5,
        enabled=False,
    )
    assert profile["leverage"] == 1000


def test_virtual_demo_rejects_leverage_above_1000(demo_db):
    with pytest.raises(ValueError, match="between 1 and 1000"):
        demo_account.open_simulated_position(
            account_id=demo_db["id"],
            symbol="XAUUSD",
            direction="BUY",
            quantity=1,
            entry_price=2000,
            leverage=1001,
            stop_loss=1999.75,
        )

from datetime import datetime, timezone
import sqlite3
from datetime import timedelta

import pytest

from app.live.account_risk import evaluate_account_wide_risk


@pytest.fixture
def risk_db(tmp_path):
    db = sqlite3.connect(tmp_path / "account-risk.sqlite3")
    db.row_factory = sqlite3.Row
    db.execute("""
        CREATE TABLE mt5_execution_commands (
            command_id TEXT PRIMARY KEY,
            profile_id TEXT NOT NULL,
            broker TEXT NOT NULL,
            account_id TEXT NOT NULL,
            server_name TEXT NOT NULL,
            command_type TEXT NOT NULL,
            owner_strategy TEXT NOT NULL DEFAULT 'QUICK',
            risk_cash REAL,
            estimated_margin REAL,
            state TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            updated_at TEXT
        )
    """)
    yield db
    db.close()


def _evidence(*, equity=10_000.0, positions=None, deals=None):
    return (
        {
            "connected": True,
            "authenticated": True,
            "account_snapshot_usable": True,
            "positions_snapshot_present": True,
            "positions_truncated": False,
            "broker": "HEADWAY",
            "account_id": "12345",
            "server": "Headway-Demo",
            "last_seen_at": datetime.now(timezone.utc).isoformat(),
            "balance": equity,
            "equity": equity,
            "positions": positions or [],
            "instruments": [{
                "symbol": "EURUSD",
                "trade_tick_size": 0.00001,
                "trade_tick_value": 1.0,
                "trade_tick_value_loss": 1.0,
            }],
            "deal_history_truncated": False,
            "deal_history_audit_truncated": False,
            "deal_history_audit_lookback_hours": 2160,
        },
        {
            "connected": True,
            "deals": deals or [],
            "deal_count": len(deals or []),
            "deal_history_truncated": False,
            "deal_history_audit_truncated": False,
            "deal_history_audit_lookback_hours": 2160,
        },
    )


def test_account_daily_loss_guard_uses_realised_deals_and_floating_pnl(risk_db):
    now = datetime.now(timezone.utc)
    bridge, history = _evidence(deals=[{
        "ticket": "deal-loss-1",
        "time_msc": int(now.timestamp() * 1000),
        "profit": -60.0,
        "commission": -10.0,
        "swap": 0.0,
        "fee": -5.0,
    }])
    result = evaluate_account_wide_risk(
        "profile-a", bridge, history, connection=risk_db, now=now,
    )
    assert result["daily_net_pnl"] == pytest.approx(-75.0)
    assert result["daily_loss_r"] == pytest.approx(3.0)
    assert result["new_positions_allowed"] is False
    assert "DAILY_LOSS_LIMIT_REACHED" in result["blockers"]


def test_account_drawdown_guard_persists_high_water_mark(risk_db):
    bridge, history = _evidence(equity=10_000)
    first = evaluate_account_wide_risk(
        "profile-a", bridge, history, connection=risk_db,
    )
    assert first["peak_equity"] == pytest.approx(10_000)
    bridge, history = _evidence(equity=8_900)
    second = evaluate_account_wide_risk(
        "profile-a", bridge, history, connection=risk_db,
    )
    assert second["peak_equity"] == pytest.approx(10_000)
    assert second["drawdown_percent"] == pytest.approx(11.0)
    assert second["new_positions_allowed"] is False
    assert "MAX_EQUITY_DRAWDOWN_REACHED" in second["blockers"]


def test_account_exposure_includes_manual_and_other_strategy_positions(risk_db):
    bridge, history = _evidence(positions=[{
        "ticket": "manual-position-1",
        "position_id": "manual-position-1",
        "symbol": "EURUSD",
        "direction": "BUY",
        "volume": 0.30,
        "price_open": 1.1000,
        "price_current": 1.1000,
        "stop_loss": 1.0990,
        "profit": 0.0,
        "swap": 0.0,
    }])
    result = evaluate_account_wide_risk(
        "profile-a", bridge, history,
        candidate_risk_cash=25.0, connection=risk_db,
    )
    assert result["open_position_stop_risk_cash"] == pytest.approx(30.0)
    assert result["projected_open_risk_cash"] == pytest.approx(55.0)
    assert result["new_positions_allowed"] is False
    assert "ACCOUNT_WIDE_OPEN_RISK_LIMIT_EXCEEDED" in result["blockers"]


def test_account_exposure_includes_quick_and_long_pending_reservations(risk_db):
    now = datetime.now(timezone.utc).isoformat()
    risk_db.execute("""
        INSERT INTO mt5_execution_commands
        (command_id,profile_id,broker,account_id,server_name,command_type,
         owner_strategy,risk_cash,estimated_margin,state,expires_at)
        VALUES ('quick-pending','profile-a','HEADWAY','12345','Headway-Demo',
                'OPEN','QUICK',30,100,'UNKNOWN',?)
    """, (now,))
    bridge, history = _evidence()
    result = evaluate_account_wide_risk(
        "profile-a", bridge, history,
        candidate_risk_cash=25.0, connection=risk_db,
    )
    assert result["pending_entry_risk_cash"] == pytest.approx(30.0)
    assert result["pending_entry_count"] == 1
    assert result["projected_open_risk_cash"] == pytest.approx(55.0)
    assert result["new_positions_allowed"] is False


def test_expired_unknown_command_keeps_its_account_risk_reservation(risk_db):
    risk_db.execute("""
        INSERT INTO mt5_execution_commands
        (command_id,profile_id,broker,account_id,server_name,command_type,
         owner_strategy,risk_cash,estimated_margin,state,expires_at)
        VALUES ('uncertain-long','profile-a','HEADWAY','12345','Headway-Demo',
                'OPEN','LONG',40,100,'UNKNOWN','2000-01-01T00:00:00+00:00')
    """)
    bridge, history = _evidence()
    result = evaluate_account_wide_risk(
        "profile-a", bridge, history, connection=risk_db,
    )
    assert result["pending_entry_risk_cash"] == pytest.approx(40.0)
    assert result["new_positions_allowed"] is True


def test_open_position_without_protective_stop_blocks_all_new_entries(risk_db):
    bridge, history = _evidence(positions=[{
        "ticket": "unprotected-1",
        "position_id": "unprotected-1",
        "symbol": "EURUSD",
        "direction": "BUY",
        "volume": 0.01,
        "price_open": 1.1000,
        "price_current": 1.1000,
        "stop_loss": None,
        "profit": 0.0,
        "swap": 0.0,
    }])
    with pytest.raises(ValueError, match="every open position needs a valid protective stop"):
        evaluate_account_wide_risk(
            "profile-a", bridge, history, connection=risk_db,
        )


def test_incomplete_mt5_deal_audit_blocks_account_risk_approval(risk_db):
    bridge, history = _evidence()
    history["deal_history_audit_truncated"] = True
    with pytest.raises(ValueError, match="deal history is incomplete"):
        evaluate_account_wide_risk(
            "profile-a", bridge, history, connection=risk_db,
        )


def test_account_risk_isolated_by_exact_broker_account_and_server(risk_db):
    bridge, history = _evidence(equity=10_000)
    evaluate_account_wide_risk("profile-a", bridge, history, connection=risk_db)
    other_bridge, other_history = _evidence(equity=20_000)
    other_bridge["account_id"] = "other-account"
    other = evaluate_account_wide_risk(
        "profile-a", other_bridge, other_history, connection=risk_db,
    )
    assert other["peak_equity"] == pytest.approx(20_000)
    assert other["drawdown_percent"] == pytest.approx(0.0)



def test_executed_fill_stays_reserved_until_a_newer_mt5_position_snapshot(risk_db):
    now = datetime.now(timezone.utc)
    bridge, history = _evidence()
    bridge["last_seen_at"] = (now - timedelta(seconds=5)).isoformat()
    risk_db.execute("""
        INSERT INTO mt5_execution_commands
        (command_id,profile_id,broker,account_id,server_name,command_type,
         owner_strategy,risk_cash,estimated_margin,state,expires_at,updated_at)
        VALUES ('just-filled','profile-a','HEADWAY','12345','Headway-Demo',
                'OPEN','QUICK',30,100,'EXECUTED','2099-01-01T00:00:00+00:00',?)
    """, (now.isoformat(),))
    result = evaluate_account_wide_risk(
        "profile-a", bridge, history,
        candidate_risk_cash=25.0, connection=risk_db, now=now,
    )
    assert result["pending_entry_risk_cash"] == pytest.approx(30.0)
    assert result["new_positions_allowed"] is False



@pytest.mark.parametrize("stop_loss", [1.1020, 1.099005])
def test_wrong_side_or_off_tick_position_stop_blocks_account_risk(
    risk_db, stop_loss,
):
    bridge, history = _evidence(positions=[{
        "ticket": "invalid-stop-position",
        "position_id": "invalid-stop-position",
        "symbol": "EURUSD",
        "direction": "BUY",
        "volume": 0.10,
        "price_open": 1.1000,
        "price_current": 1.1010,
        "stop_loss": stop_loss,
        "profit": 0.0,
        "swap": 0.0,
    }])
    with pytest.raises(ValueError, match="every open position needs a valid protective stop"):
        evaluate_account_wide_risk(
            "profile-a", bridge, history, connection=risk_db,
        )


def test_quick_and_long_pending_entries_share_one_account_risk_budget(risk_db):
    now = datetime.now(timezone.utc).isoformat()
    risk_db.executemany("""
        INSERT INTO mt5_execution_commands
        (command_id,profile_id,broker,account_id,server_name,command_type,
         owner_strategy,risk_cash,estimated_margin,state,expires_at)
        VALUES (?, 'profile-a', 'HEADWAY', '12345', 'Headway-Demo',
                'OPEN', ?, ?, 100, 'UNKNOWN', ?)
    """, [
        ("quick-reservation", "QUICK", 15.0, now),
        ("long-reservation", "LONG", 20.0, now),
    ])
    bridge, history = _evidence()
    result = evaluate_account_wide_risk(
        "profile-a", bridge, history,
        candidate_risk_cash=20.0, connection=risk_db,
    )
    assert result["pending_entry_count"] == 2
    assert result["pending_entry_risk_cash"] == pytest.approx(35.0)
    assert result["projected_open_risk_cash"] == pytest.approx(55.0)
    assert result["new_positions_allowed"] is False
    assert "ACCOUNT_WIDE_OPEN_RISK_LIMIT_EXCEEDED" in result["blockers"]



def test_executed_fill_moves_from_reservation_to_position_risk_without_double_counting(risk_db):
    now = datetime.now(timezone.utc)
    bridge, history = _evidence(positions=[{
        "ticket": "filled-position-1",
        "position_id": "filled-position-1",
        "symbol": "EURUSD",
        "direction": "BUY",
        "volume": 0.30,
        "price_open": 1.1000,
        "price_current": 1.1010,
        "stop_loss": 1.0990,
        "profit": 0.0,
        "swap": 0.0,
    }])
    bridge["last_seen_at"] = (now + timedelta(seconds=2)).isoformat()
    risk_db.execute("""
        INSERT INTO mt5_execution_commands
        (command_id,profile_id,broker,account_id,server_name,command_type,
         owner_strategy,risk_cash,estimated_margin,state,expires_at,updated_at)
        VALUES ('filled-and-snapshotted','profile-a','HEADWAY','12345','Headway-Demo',
                'OPEN','QUICK',30,100,'EXECUTED','2099-01-01T00:00:00+00:00',?)
    """, (now.isoformat(),))

    result = evaluate_account_wide_risk(
        "profile-a", bridge, history,
        candidate_risk_cash=15.0, connection=risk_db, now=now,
    )

    assert result["open_position_stop_risk_cash"] == pytest.approx(30.0)
    assert result["pending_entry_risk_cash"] == pytest.approx(0.0)
    assert result["projected_open_risk_cash"] == pytest.approx(45.0)
    assert result["new_positions_allowed"] is True


def test_accepted_command_keeps_reservation_after_command_expiry(risk_db):
    risk_db.execute("""
        INSERT INTO mt5_execution_commands
        (command_id,profile_id,broker,account_id,server_name,command_type,
         owner_strategy,risk_cash,estimated_margin,state,expires_at)
        VALUES ('accepted-long','profile-a','HEADWAY','12345','Headway-Demo',
                'OPEN','LONG',40,100,'ACCEPTED','2000-01-01T00:00:00+00:00')
    """)
    bridge, history = _evidence()

    result = evaluate_account_wide_risk(
        "profile-a", bridge, history, connection=risk_db,
    )

    assert result["pending_entry_risk_cash"] == pytest.approx(40.0)
    assert result["pending_entry_count"] == 1


def test_pending_command_with_missing_risk_reservation_blocks_account_risk(risk_db):
    risk_db.execute("""
        INSERT INTO mt5_execution_commands
        (command_id,profile_id,broker,account_id,server_name,command_type,
         owner_strategy,risk_cash,estimated_margin,state,expires_at)
        VALUES ('unknown-without-risk','profile-a','HEADWAY','12345','Headway-Demo',
                'OPEN','QUICK',NULL,100,'UNKNOWN','2000-01-01T00:00:00+00:00')
    """)
    bridge, history = _evidence()

    with pytest.raises(ValueError, match="pending command risk"):
        evaluate_account_wide_risk(
            "profile-a", bridge, history, connection=risk_db,
        )

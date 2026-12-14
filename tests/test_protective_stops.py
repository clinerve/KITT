from contextlib import contextmanager
from datetime import datetime, timezone
import sqlite3

import pytest

from app.live import protective_stops


@pytest.fixture
def monitor_db(monkeypatch):
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE quick_session_execution_ownership (
            session_id TEXT, profile_id TEXT, broker TEXT,
            broker_account_id TEXT, server_name TEXT,
            magic_number INTEGER, comment_tag TEXT, created_at TEXT
        );
        CREATE TABLE long_trading_account_ownership (
            profile_id TEXT, broker TEXT, broker_account_id TEXT,
            server_name TEXT, magic_number INTEGER, comment_tag TEXT
        );
        CREATE TABLE mt5_execution_commands (
            command_id TEXT, profile_id TEXT, broker TEXT, account_id TEXT,
            server_name TEXT, command_type TEXT, owner_strategy TEXT,
            long_account_id TEXT, quick_session_id TEXT,
            position_ticket TEXT, position_identifier TEXT,
            position_magic INTEGER, position_comment TEXT, symbol TEXT,
            direction TEXT, state TEXT, stop_loss REAL, take_profit REAL,
            result_json TEXT, created_at TEXT, updated_at TEXT
        );
    """)
    @contextmanager
    def connection():
        yield db
    monkeypatch.setattr(protective_stops, "get_connection", connection)
    monkeypatch.setattr(protective_stops, "get_profile_broker", lambda profile_id: {
        "broker": "HEADWAY", "account_id": "12345", "server_name": "Headway-Demo",
    })
    monkeypatch.setattr(protective_stops, "_position_management_terminal", lambda *args: True)
    yield db
    db.close()


def _bridge(positions):
    return {
        "connected": True, "authenticated": True,
        "account_snapshot_usable": True,
        "positions_snapshot_present": True, "positions_truncated": False,
        "broker": "HEADWAY", "account_id": "12345", "server": "Headway-Demo",
        "instruments": [{
            "symbol": "EURUSD", "trade_tick_size": 0.00001,
            "bid": 1.1010, "ask": 1.1011,
        }],
        "positions": positions,
    }


def _position(*, stop_loss=None, take_profit=1.1030,
              comment="KQABCDEF1234:123456789012",
              magic=123456, current=1.1010):
    return {
        "ticket": "90001", "position_id": "90001",
        "symbol": "EURUSD", "direction": "BUY",
        "volume": 0.10, "price_open": 1.1000,
        "price_current": current, "stop_loss": stop_loss,
        "take_profit": take_profit, "profit": 10.0, "swap": 0.0,
        "magic": magic, "comment": comment,
    }


def _add_quick_owner_and_open(db, *, stop_loss=1.0990, comment="KQABCDEF1234:123456789012"):
    db.execute("""
        INSERT INTO quick_session_execution_ownership
        VALUES ('session-1','profile-a','HEADWAY','12345','Headway-Demo',
                123456,'KQABCDEF1234','2026-12-13T00:00:00+00:00')
    """)
    db.execute("""
        INSERT INTO mt5_execution_commands (
            command_id,profile_id,broker,account_id,server_name,command_type,
            owner_strategy,long_account_id,quick_session_id,position_ticket,
            position_identifier,position_magic,position_comment,symbol,direction,
            state,stop_loss,take_profit,result_json,created_at,updated_at
        ) VALUES ('command-1','profile-a','HEADWAY','12345','Headway-Demo',
                'OPEN','QUICK',NULL,'session-1',NULL,NULL,123456,?,'EURUSD','BUY',
                'EXECUTED',?,1.1030,'{}','2026-12-13T00:00:00+00:00',
                '2026-12-13T00:00:00+00:00')
    """, (comment, stop_loss))


def test_missing_quick_stop_queues_only_original_verified_stop(monitor_db, monkeypatch):
    _add_quick_owner_and_open(monitor_db)
    queued = []
    monkeypatch.setattr(protective_stops, "queue_demo_position_management",
                        lambda *args, **kwargs: queued.append(kwargs) or {"command_id": "repair-1"})
    result = protective_stops.audit_protective_stops(
        "profile-a", bridge=_bridge([_position()]),
    )
    assert result["status"] == "attention_required"
    assert result["repair_queued_count"] == 1
    assert result["findings"][0]["status"] == "STOP_MISSING"
    assert result["findings"][0]["repair"] == "QUEUED"
    assert queued[0]["action"] == "MODIFY"
    assert queued[0]["stop_loss"] == pytest.approx(1.0990)
    assert queued[0]["take_profit"] == pytest.approx(1.1030)
    assert queued[0]["owner_magic"] == 123456


def test_manual_position_without_stop_is_reported_never_modified(monitor_db, monkeypatch):
    queued = []
    monkeypatch.setattr(protective_stops, "queue_demo_position_management",
                        lambda *args, **kwargs: queued.append(kwargs))
    result = protective_stops.audit_protective_stops(
        "profile-a", bridge=_bridge([_position(stop_loss=None, comment="manual", magic=0)]),
    )
    assert result["unprotected_count"] == 1
    assert result["repair_queued_count"] == 0
    assert result["findings"][0]["status"] == "MANUAL_OR_UNVERIFIED_POSITION_WITHOUT_VALID_STOP"
    assert queued == []


def test_valid_stop_is_clear_and_does_not_queue_modify(monitor_db, monkeypatch):
    _add_quick_owner_and_open(monitor_db)
    queued = []
    monkeypatch.setattr(protective_stops, "queue_demo_position_management",
                        lambda *args, **kwargs: queued.append(kwargs))
    result = protective_stops.audit_protective_stops(
        "profile-a", bridge=_bridge([_position(stop_loss=1.0995)]),
    )
    assert result["status"] == "clear"
    assert result["protected_count"] == 1
    assert result["unprotected_count"] == 0
    assert queued == []


def test_tighter_stop_is_preserved_even_if_different_from_original(monitor_db, monkeypatch):
    _add_quick_owner_and_open(monitor_db)
    queued = []
    monkeypatch.setattr(protective_stops, "queue_demo_position_management",
                        lambda *args, **kwargs: queued.append(kwargs))
    result = protective_stops.audit_protective_stops(
        "profile-a", bridge=_bridge([_position(stop_loss=1.1000)]),
    )
    assert result["status"] == "clear"
    assert result["protected_count"] == 1
    assert result["findings"][0]["status"] == "PROTECTED_TIGHTER_THAN_ORIGINAL"
    assert queued == []


def test_weakened_stop_is_restored_to_original_open_risk_level(monitor_db, monkeypatch):
    _add_quick_owner_and_open(monitor_db)
    queued = []
    monkeypatch.setattr(protective_stops, "queue_demo_position_management",
                        lambda *args, **kwargs: queued.append(kwargs) or {"command_id": "repair-2"})
    result = protective_stops.audit_protective_stops(
        "profile-a", bridge=_bridge([_position(stop_loss=1.0980)]),
    )
    assert result["repair_queued_count"] == 1
    assert queued[0]["stop_loss"] == pytest.approx(1.0990)


def test_original_stop_already_crossed_is_never_restored(monitor_db, monkeypatch):
    _add_quick_owner_and_open(monitor_db)
    queued = []
    monkeypatch.setattr(protective_stops, "queue_demo_position_management",
                        lambda *args, **kwargs: queued.append(kwargs))
    result = protective_stops.audit_protective_stops(
        "profile-a", bridge=_bridge([_position(stop_loss=None, current=1.0980)]),
    )
    assert result["repair_queued_count"] == 0
    assert result["findings"][0]["status"] == "ORIGINAL_STOP_NO_LONGER_SAFE_TO_RESTORE"
    assert queued == []


def test_incomplete_position_snapshot_blocks_audit_and_repairs(monitor_db, monkeypatch):
    _add_quick_owner_and_open(monitor_db)
    queued = []
    monkeypatch.setattr(protective_stops, "queue_demo_position_management",
                        lambda *args, **kwargs: queued.append(kwargs))
    bridge = _bridge([_position()])
    bridge["positions_truncated"] = True
    result = protective_stops.audit_protective_stops("profile-a", bridge=bridge)
    assert result["status"] == "blocked"
    assert result["complete"] is False
    assert result["repair_queued_count"] == 0
    assert queued == []


def test_stop_without_unique_original_open_record_is_not_modified(monitor_db, monkeypatch):
    monitor_db.execute("""
        INSERT INTO quick_session_execution_ownership
        VALUES ('session-1','profile-a','HEADWAY','12345','Headway-Demo',
                123456,'KQABCDEF1234','2026-12-13T00:00:00+00:00')
    """)
    queued = []
    monkeypatch.setattr(protective_stops, "queue_demo_position_management",
                        lambda *args, **kwargs: queued.append(kwargs))
    result = protective_stops.audit_protective_stops(
        "profile-a", bridge=_bridge([_position()]),
    )
    assert result["repair_queued_count"] == 0
    assert result["findings"][0]["status"] == "ORIGINAL_PROTECTIVE_LEVELS_UNVERIFIED"
    assert queued == []


def test_invalid_wrong_side_stop_can_be_replaced_only_by_original_safe_stop(monitor_db, monkeypatch):
    _add_quick_owner_and_open(monitor_db)
    queued = []
    monkeypatch.setattr(protective_stops, "queue_demo_position_management",
                        lambda *args, **kwargs: queued.append(kwargs) or {"command_id": "repair-3"})
    result = protective_stops.audit_protective_stops(
        "profile-a", bridge=_bridge([_position(stop_loss=1.1020)]),
    )
    assert result["repair_queued_count"] == 1
    assert queued[0]["stop_loss"] == pytest.approx(1.0990)


def test_long_owned_position_uses_long_management_path(monitor_db, monkeypatch):
    monitor_db.execute("""
        INSERT INTO long_trading_account_ownership
        VALUES ('profile-a','HEADWAY','12345','Headway-Demo',7654321,'KL0123456789')
    """)
    comment = "KL0123456789:ABCDEF123456"
    monitor_db.execute("""
        INSERT INTO mt5_execution_commands (
            command_id,profile_id,broker,account_id,server_name,command_type,
            owner_strategy,long_account_id,quick_session_id,position_ticket,
            position_identifier,position_magic,position_comment,symbol,direction,
            state,stop_loss,take_profit,result_json,created_at,updated_at
        ) VALUES ('command-long','profile-a','HEADWAY','12345','Headway-Demo',
                'OPEN','LONG','KL0123456789',NULL,NULL,NULL,7654321,?,'EURUSD','BUY',
                'EXECUTED',1.0990,1.1030,'{}','2026-12-13T00:00:00+00:00',
                '2026-12-13T00:00:00+00:00')
    """, (comment,))
    queued = []
    monkeypatch.setattr(protective_stops, "queue_long_position_management",
                        lambda *args, **kwargs: queued.append(kwargs) or {"command_id": "repair-long"})
    result = protective_stops.audit_protective_stops(
        "profile-a", bridge=_bridge([_position(comment=comment, magic=7654321)]),
    )
    assert result["repair_queued_count"] == 1
    assert queued[0]["action"] == "MODIFY"
    assert queued[0]["stop_loss"] == pytest.approx(1.0990)



def test_valid_stop_with_missing_long_take_profit_queues_verified_target_repair(
    monitor_db, monkeypatch
):
    monitor_db.execute("""
        INSERT INTO long_trading_account_ownership
        VALUES ('profile-a','HEADWAY','12345','Headway-Demo',7654321,'KL0123456789')
    """)
    comment = "KL0123456789:ABCDEF123456"
    monitor_db.execute("""
        INSERT INTO mt5_execution_commands (
            command_id,profile_id,broker,account_id,server_name,command_type,
            owner_strategy,long_account_id,quick_session_id,position_ticket,
            position_identifier,position_magic,position_comment,symbol,direction,
            state,stop_loss,take_profit,result_json,created_at,updated_at
        ) VALUES ('command-long-tp','profile-a','HEADWAY','12345','Headway-Demo',
                'OPEN','LONG','KL0123456789',NULL,NULL,NULL,7654321,?,'EURUSD','BUY',
                'EXECUTED',1.0990,1.1030,'{}','2026-12-13T00:00:00+00:00',
                '2026-12-13T00:00:00+00:00')
    """, (comment,))
    queued = []
    monkeypatch.setattr(
        protective_stops, "queue_long_position_management",
        lambda *args, **kwargs: queued.append(kwargs) or {"command_id": "repair-long-tp"},
    )

    result = protective_stops.audit_protective_stops(
        "profile-a",
        bridge=_bridge([_position(
            stop_loss=1.0990, take_profit=None,
            comment=comment, magic=7654321,
        )]),
    )

    assert result["repair_queued_count"] == 1
    assert result["unprotected_count"] == 1
    assert result["findings"][0]["status"] == "TAKE_PROFIT_MISSING"
    assert queued[0]["stop_loss"] == pytest.approx(1.0990)
    assert queued[0]["take_profit"] == pytest.approx(1.1030)


def test_weakened_long_take_profit_is_restored_without_loosening_tighter_stop(
    monitor_db, monkeypatch
):
    monitor_db.execute("""
        INSERT INTO long_trading_account_ownership
        VALUES ('profile-a','HEADWAY','12345','Headway-Demo',7654321,'KL0123456789')
    """)
    comment = "KL0123456789:ABCDEF123456"
    monitor_db.execute("""
        INSERT INTO mt5_execution_commands (
            command_id,profile_id,broker,account_id,server_name,command_type,
            owner_strategy,long_account_id,quick_session_id,position_ticket,
            position_identifier,position_magic,position_comment,symbol,direction,
            state,stop_loss,take_profit,result_json,created_at,updated_at
        ) VALUES ('command-long-weakened-tp','profile-a','HEADWAY','12345','Headway-Demo',
                'OPEN','LONG','KL0123456789',NULL,NULL,NULL,7654321,?,'EURUSD','BUY',
                'EXECUTED',1.0990,1.1030,'{}','2026-12-13T00:00:00+00:00',
                '2026-12-13T00:00:00+00:00')
    """, (comment,))
    queued = []
    monkeypatch.setattr(
        protective_stops, "queue_long_position_management",
        lambda *args, **kwargs: queued.append(kwargs) or {"command_id": "repair-long-tp-weakened"},
    )

    result = protective_stops.audit_protective_stops(
        "profile-a",
        bridge=_bridge([_position(
            stop_loss=1.1000, take_profit=1.1020,
            comment=comment, magic=7654321,
        )]),
    )

    assert result["repair_queued_count"] == 1
    assert result["findings"][0]["status"] == "PROTECTIVE_LEVEL_WEAKENED"
    assert queued[0]["stop_loss"] == pytest.approx(1.1000)
    assert queued[0]["take_profit"] == pytest.approx(1.1030)


def test_account_binding_mismatch_blocks_stop_audit(monitor_db):
    bridge = _bridge([_position()])
    bridge["account_id"] = "wrong-account"
    result = protective_stops.audit_protective_stops("profile-a", bridge=bridge)
    assert result["status"] == "blocked"
    assert result["blockers"] == ["MT5_ACCOUNT_BINDING_MISMATCH"]



def test_stop_repair_preserves_a_more_protective_existing_take_profit(monitor_db, monkeypatch):
    _add_quick_owner_and_open(monitor_db)
    position = _position(stop_loss=1.0980)
    position["take_profit"] = 1.1040
    queued = []
    monkeypatch.setattr(protective_stops, "queue_demo_position_management",
                        lambda *args, **kwargs: queued.append(kwargs) or {"command_id": "repair-tp"})
    result = protective_stops.audit_protective_stops(
        "profile-a", bridge=_bridge([position]),
    )
    assert result["repair_queued_count"] == 1
    assert queued[0]["take_profit"] == pytest.approx(1.1040)



def test_missing_sell_stop_restores_original_sell_protection(monitor_db, monkeypatch):
    monitor_db.execute("""
        INSERT INTO quick_session_execution_ownership
        VALUES ('session-1','profile-a','HEADWAY','12345','Headway-Demo',
                123456,'KQABCDEF1234','2026-12-13T00:00:00+00:00')
    """)
    comment = "KQABCDEF1234:123456789012"
    monitor_db.execute("""
        INSERT INTO mt5_execution_commands (
            command_id,profile_id,broker,account_id,server_name,command_type,
            owner_strategy,long_account_id,quick_session_id,position_ticket,
            position_identifier,position_magic,position_comment,symbol,direction,
            state,stop_loss,take_profit,result_json,created_at,updated_at
        ) VALUES ('command-sell','profile-a','HEADWAY','12345','Headway-Demo',
                'OPEN','QUICK',NULL,'session-1',NULL,NULL,123456,?,'EURUSD','SELL',
                'EXECUTED',1.1010,1.0970,'{}','2026-12-13T00:00:00+00:00',
                '2026-12-13T00:00:00+00:00')
    """, (comment,))
    position = {
        "ticket": "90002", "position_id": "90002",
        "symbol": "EURUSD", "direction": "SELL",
        "volume": 0.10, "price_open": 1.1000,
        "price_current": 1.0990, "stop_loss": None,
        "take_profit": 1.0970, "profit": 10.0, "swap": 0.0,
        "magic": 123456, "comment": comment,
    }
    queued = []
    monkeypatch.setattr(protective_stops, "queue_demo_position_management",
                        lambda *args, **kwargs: queued.append(kwargs) or {"command_id": "repair-sell"})
    result = protective_stops.audit_protective_stops(
        "profile-a", bridge=_bridge([position]),
    )
    assert result["repair_queued_count"] == 1
    assert queued[0]["stop_loss"] == pytest.approx(1.1010)
    assert queued[0]["take_profit"] == pytest.approx(1.0970)



def test_recent_rejected_stop_repair_is_not_requeued_on_every_heartbeat(monitor_db, monkeypatch):
    _add_quick_owner_and_open(monitor_db)
    now = datetime.now(timezone.utc).isoformat()
    monitor_db.execute("""
        INSERT INTO mt5_execution_commands (
            command_id,profile_id,broker,account_id,server_name,command_type,
            owner_strategy,long_account_id,quick_session_id,position_ticket,
            position_identifier,position_magic,position_comment,symbol,direction,
            state,stop_loss,take_profit,result_json,created_at,updated_at
        ) VALUES (
            'rejected-repair','profile-a','HEADWAY','12345','Headway-Demo',
            'MODIFY','QUICK',NULL,'session-1','89999','90001',123456,
            'KQABCDEF1234:123456789012','EURUSD','BUY','REJECTED',
            1.0990,1.1030,'{}',?,?
        )
    """, (now, now))
    queued = []
    monkeypatch.setattr(protective_stops, "queue_demo_position_management",
                        lambda *args, **kwargs: queued.append(kwargs))
    result = protective_stops.audit_protective_stops(
        "profile-a", bridge=_bridge([_position()]),
    )
    assert result["repair_queued_count"] == 0
    assert result["findings"][0]["repair"] == "COOLDOWN_AFTER_REJECTION"
    assert result["findings"][0]["last_command_id"] == "rejected-repair"
    assert queued == []

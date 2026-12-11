import json
import sqlite3

import pytest

from app.services import learning


def make_database(path):
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.executescript("""
        CREATE TABLE kitt_demo_positions (
            id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            direction TEXT NOT NULL,
            quantity REAL NOT NULL,
            quantity_unit TEXT NOT NULL DEFAULT 'UNITS',
            contract_size REAL NOT NULL DEFAULT 1.0,
            contract_size_source TEXT NOT NULL DEFAULT 'UNIT_QUANTITY',
            entry_price REAL NOT NULL,
            close_price REAL,
            stop_loss REAL,
            target_price REAL,
            realised_pnl REAL,
            status TEXT NOT NULL,
            opened_at TEXT NOT NULL,
            closed_at TEXT
        );
        CREATE TABLE kitt_demo_ledger (
            id INTEGER PRIMARY KEY,
            account_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            reference_id TEXT,
            description TEXT NOT NULL
        );
    """)
    return connection


@pytest.fixture
def demo_db(tmp_path, monkeypatch):
    path = tmp_path / "kitt.db"
    connection = make_database(path)
    def connect():
        connection = sqlite3.connect(path)
        connection.row_factory = sqlite3.Row
        return connection

    monkeypatch.setattr(learning, "get_connection", connect)
    yield connection
    connection.close()


def insert_closed_position(db, position_id="demo-1", pnl=12.5):
    db.execute("""
        INSERT INTO kitt_demo_positions (
            id, account_id, symbol, direction, quantity,
            quantity_unit, contract_size, contract_size_source,
            entry_price, close_price, stop_loss, target_price,
            realised_pnl, status, opened_at, closed_at
        ) VALUES (?, 'account-1', 'EURUSD', 'BUY', 0.01,
                  'LOTS', 100000, 'TEST_BROKER_METADATA',
                  1.1, 1.1125, 1.095, 1.12, ?, 'CLOSED',
                  '2026-01-01T10:00:00Z', '2026-01-01T11:00:00Z')
    """, (position_id, pnl))
    db.execute("""
        INSERT INTO kitt_demo_ledger (
            account_id, event_type, reference_id, description
        ) VALUES ('account-1', 'POSITION_CLOSED', ?, 'TARGET_REFERENCE_REACHED')
    """, (position_id,))
    db.commit()


def test_closed_demo_position_becomes_immutable_learning_observation(demo_db):
    insert_closed_position(demo_db)
    first = learning.record_demo_learning_observation("demo-1")
    second = learning.record_demo_learning_observation("demo-1")

    assert first["status"] == "recorded"
    assert first["source"] == "internal_demo"
    assert first["outcome"] == "win"
    assert second["learning_record_id"] == first["learning_record_id"]

    learning.initialize_learning_schema()
    row = demo_db.execute(
        "SELECT * FROM demo_learning_records WHERE demo_position_id = 'demo-1'"
    ).fetchone()
    snapshot = json.loads(row["feature_snapshot"])
    assert snapshot["source"] == "internal_demo"
    assert snapshot["symbol"] == "EURUSD"
    assert snapshot["timeframe"] == "UNKNOWN"
    assert snapshot["net_pnl"] == 12.5
    assert snapshot["quantity"] == 0.01
    assert snapshot["quantity_unit"] == "LOTS"
    assert snapshot["contract_size"] == 100000.0
    assert snapshot["contract_size_source"] == "TEST_BROKER_METADATA"
    assert row["exit_reason"] == "TARGET_REFERENCE_REACHED"


def test_demo_learning_sync_only_ingests_closed_positions(demo_db):
    insert_closed_position(demo_db)
    demo_db.execute("""
        INSERT INTO kitt_demo_positions (
            id, account_id, symbol, direction, quantity,
            entry_price, status, opened_at
        ) VALUES ('open-1', 'account-1', 'XAUUSD', 'SELL', 1,
                  2650, 'OPEN', '2026-01-01T10:00:00Z')
    """)
    demo_db.commit()

    result = learning.record_unobserved_demo_positions()
    assert result["checked"] == 1
    assert result["recorded"] == 1
    assert result["errors"] == []
    assert learning.record_unobserved_demo_positions()["recorded"] == 0


def test_open_demo_position_cannot_be_learned(demo_db):
    demo_db.execute("""
        INSERT INTO kitt_demo_positions (
            id, account_id, symbol, direction, quantity,
            entry_price, status, opened_at
        ) VALUES ('open-2', 'account-1', 'XAUUSD', 'SELL', 1,
                  2650, 'OPEN', '2026-01-01T10:00:00Z')
    """)
    demo_db.commit()

    with pytest.raises(ValueError, match="Closed DEMO position"):
        learning.record_demo_learning_observation("open-2")


def test_learning_summary_reports_demo_observations_separately(demo_db):
    insert_closed_position(demo_db, pnl=-4.0)
    learning.record_demo_learning_observation("demo-1")

    summary = learning.get_learning_summary()
    assert summary["demo_learning"]["observations"] == 1
    assert summary["demo_learning"]["losses"] == 1
    assert summary["demo_learning"]["total_net_pnl"] == -4.0
    assert summary["total_observations_all_sources"] == 1


def test_demo_learning_reconciliation_retries_unobserved_closed_positions(demo_db):
    insert_closed_position(demo_db, position_id="retry-me", pnl=3.25)

    first = learning.record_unobserved_demo_positions(limit=10)
    second = learning.record_unobserved_demo_positions(limit=10)

    assert first["checked"] == 1
    assert first["recorded"] == 1
    assert first["errors"] == []
    assert second["checked"] == 0
    assert second["recorded"] == 0

from contextlib import contextmanager
import sqlite3

import pytest

from app.services.long_trading_learning import record_verified_long_outcomes


@pytest.fixture
def ledger_db(tmp_path):
    path = tmp_path / "long-learning.db"

    @contextmanager
    def connect():
        db = sqlite3.connect(path)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    with connect() as db:
        db.execute("""
            CREATE TABLE long_trading_position_ledger (
                profile_id TEXT, broker TEXT, broker_account_id TEXT, server_name TEXT,
                position_ticket TEXT, symbol TEXT, direction TEXT, volume REAL,
                original_volume REAL, entry_price REAL, status TEXT, gross_pnl REAL, commission REAL,
                swap REAL, fees REAL, net_pnl REAL, opened_at TEXT, closed_at TEXT
            )
        """)
    return connect


def insert_closed(connect, *, profile="p1", account="a1", ticket="pos-1", net=4.5):
    with connect() as db:
        db.execute("""
            INSERT INTO long_trading_position_ledger (
                profile_id,broker,broker_account_id,server_name,position_ticket,
                symbol,direction,volume,original_volume,entry_price,status,
                gross_pnl,commission,swap,fees,net_pnl,opened_at,closed_at
            ) VALUES (
                ?, 'HEADWAY', ?, 'Headway-Demo', ?, 'EURUSD', 'BUY', 0.06, 0.1,
                1.1, 'CLOSED', ?, -0.2, -0.1, -0.05, ?,
                '2026-12-01T10:00:00Z', '2026-12-01T11:00:00Z'
            )
        """, (profile, account, ticket, net + 0.35, net))


def ingest(connect, *, profile="p1", account="a1", mode="DEMO"):
    return record_verified_long_outcomes(
        profile, "HEADWAY", account, "Headway-Demo", mode,
        connection_factory=connect,
    )


def test_verified_long_outcome_is_account_scoped_and_idempotent(ledger_db):
    insert_closed(ledger_db)
    first = ingest(ledger_db)
    second = ingest(ledger_db)

    assert first["recorded"] == 1
    assert first["source"] == "broker_long"
    assert second["recorded"] == 0
    assert second["unchanged"] == 1
    with ledger_db() as db:
        rows = db.execute("SELECT * FROM long_learning_records").fetchall()
    assert len(rows) == 1
    assert rows[0]["outcome"] == "win"
    assert rows[0]["account_mode"] == "DEMO"


def test_corrected_broker_outcome_creates_auditable_new_version(ledger_db):
    insert_closed(ledger_db)
    ingest(ledger_db)
    with ledger_db() as db:
        db.execute("""
            UPDATE long_trading_position_ledger
            SET gross_pnl=1.35, net_pnl=1.0
            WHERE position_ticket='pos-1'
        """)

    result = ingest(ledger_db)
    assert result["recorded"] == 1
    with ledger_db() as db:
        rows = db.execute("""
            SELECT net_pnl,outcome,is_current
            FROM long_learning_records ORDER BY id
        """).fetchall()
    assert [(r["net_pnl"], r["outcome"], r["is_current"]) for r in rows] == [
        (4.5, "win", 0), (1.0, "win", 1)
    ]


def test_long_learning_isolated_between_broker_accounts(ledger_db):
    insert_closed(ledger_db, account="a1", ticket="same-position")
    insert_closed(ledger_db, account="a2", ticket="same-position", net=-2.0)

    assert ingest(ledger_db, account="a1")["recorded"] == 1
    assert ingest(ledger_db, account="a2")["recorded"] == 1
    with ledger_db() as db:
        rows = db.execute("""
            SELECT broker_account_id,net_pnl FROM long_learning_records
            ORDER BY broker_account_id
        """).fetchall()
    assert [(r["broker_account_id"], r["net_pnl"]) for r in rows] == [("a1", 4.5), ("a2", -2.0)]


def test_long_learning_rejects_unknown_account_mode(ledger_db):
    insert_closed(ledger_db)
    with pytest.raises(ValueError, match="verified DEMO or REAL"):
        ingest(ledger_db, mode="UNKNOWN")

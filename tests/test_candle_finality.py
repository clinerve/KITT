import sqlite3

import pytest

from app.data.importer import read_csv_candles
from app.db import database
from app.services.live_market_feed import _normalise_candles, _normalise_closed_state


def test_provider_candle_finality_is_preserved_and_not_inferred():
    rows = _normalise_candles([
        {"timestamp": "2026-01-01T01:00:00Z", "open": 1, "high": 2, "low": 0.5, "close": 1.5, "is_closed": "open"},
        {"timestamp": "2026-01-01T00:00:00Z", "open": 1, "high": 2, "low": 0.5, "close": 1.5, "is_closed": True},
        {"timestamp": "2026-01-01T02:00:00Z", "open": 1, "high": 2, "low": 0.5, "close": 1.5},
    ])
    assert [row["is_closed"] for row in rows] == [True, False, None]


@pytest.mark.parametrize("value,expected", [
    (True, True), (False, False), (1, True), (0, False),
    ("final", True), ("forming", False), (None, None),
])
def test_closed_state_normalization(value, expected):
    assert _normalise_closed_state(value) is expected


def test_invalid_closed_state_is_rejected():
    with pytest.raises(ValueError, match="is_closed"):
        _normalise_closed_state("maybe")


def test_csv_import_accepts_text_and_preserves_closed_state():
    csv_text = (
        "timestamp,open,high,low,close,volume,is_closed\n"
        "2026-01-01T00:00:00Z,1,2,0.5,1.5,10,true\n"
        "2026-01-01T01:00:00Z,1,2,0.5,1.6,12,false\n"
    )
    report = read_csv_candles(csv_text, "EURUSD", "H1", "test")
    assert len(report["valid_candles"]) == 2
    assert [row["is_closed"] for row in report["valid_candles"]] == [True, False]


def test_database_initialization_adds_finality_column_idempotently(monkeypatch, tmp_path):
    db_path = tmp_path / "legacy.sqlite3"
    monkeypatch.setattr(database, "DATABASE_PATH", db_path)
    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)

    with sqlite3.connect(db_path) as connection:
        connection.execute("""
            CREATE TABLE market_candles (
                id INTEGER PRIMARY KEY,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                open REAL NOT NULL,
                high REAL NOT NULL,
                low REAL NOT NULL,
                close REAL NOT NULL,
                volume REAL,
                source TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(symbol, timeframe, timestamp, source)
            )
        """)

    assert database.initialize_database() is True
    assert database.initialize_database() is True
    with sqlite3.connect(db_path) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(market_candles)")}
    assert "is_closed" in columns

from app.db import database
from app.services.market_data import get_market_data


def test_market_data_respects_source_and_closed_candle_cutoff(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "kitt.db")
    database.initialize_database()

    rows = [
        ("EURUSD", "H1", "2026-12-10T10:00:00+00:00", 1.1, 1.2, 1.0, 1.15, 10, "mt5_bridge:exness:1", "2026-12-10T10:01:00+00:00", 1),
        ("EURUSD", "H1", "2026-12-10T11:00:00+00:00", 1.15, 1.25, 1.1, 1.2, 11, "mt5_bridge:exness:1", "2026-12-10T11:01:00+00:00", 1),
        ("EURUSD", "H1", "2026-12-10T12:00:00+00:00", 1.2, 1.3, 1.15, 1.25, 12, "mt5_bridge:exness:1", "2026-12-10T12:01:00+00:00", 1),
        ("EURUSD", "H1", "2026-12-10T10:00:00+00:00", 1.1, 1.2, 1.0, 1.15, 10, "mt5_bridge:headway:2", "2026-12-10T10:01:00+00:00", 1),
    ]
    with database.get_connection() as connection:
        connection.executemany("""
            INSERT INTO market_candles (
                symbol, timeframe, timestamp, open, high, low, close,
                volume, source, created_at, is_closed
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, rows)

    candles = get_market_data(
        "EURUSD",
        "H1",
        limit=100,
        closed_only=True,
        source="mt5_bridge:exness:1",
        through_timestamp="2026-12-10T11:00:00+00:00",
    )

    assert [row["timestamp"] for row in candles] == [
        "2026-12-10T10:00:00+00:00",
        "2026-12-10T11:00:00+00:00",
    ]
    assert {row["source"] for row in candles} == {"mt5_bridge:exness:1"}

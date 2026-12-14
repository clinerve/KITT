from app.db import database
from app.services.market_data import get_market_data_coverage


def test_coverage_keeps_instruments_and_exact_sources_separate(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "kitt.db")
    database.initialize_database()

    rows = [
        ("XAUUSD", "M5", "2026-12-10T10:00:00+00:00", 2600, 2602, 2599, 2601, 10, "mt5_ea:headway:6475712", "2026-12-10T10:05:00+00:00", 1),
        ("XAUUSD", "M5", "2026-12-10T10:05:00+00:00", 2601, 2603, 2600, 2602, 11, "mt5_ea:headway:6475712", "2026-12-10T10:10:00+00:00", 1),
        ("XAUUSD", "M5", "2026-12-10T10:00:00+00:00", 2600, 2602, 2599, 2601, 10, "mt5_ea:exness:22", "2026-12-10T10:05:00+00:00", 1),
        ("EURUSD", "M5", "2026-12-10T10:00:00+00:00", 1.1, 1.2, 1.0, 1.15, 10, "mt5_ea:headway:6475712", "2026-12-10T10:05:00+00:00", 1),
        ("EURUSD", "M5", "2026-12-10T10:05:00+00:00", 1.15, 1.2, 1.1, 1.16, 11, "mt5_ea:headway:6475712", "2026-12-10T10:10:00+00:00", 0),
    ]
    with database.get_connection() as connection:
        connection.executemany("""
            INSERT INTO market_candles (
                symbol, timeframe, timestamp, open, high, low, close,
                volume, source, created_at, is_closed
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, rows)

    report = get_market_data_coverage("M5")
    by_key = {(item["symbol"], item["source"]): item for item in report["datasets"]}

    assert report["source_isolation"] is True
    assert report["missing_instruments"] == []
    assert set(by_key) == {
        ("XAUUSD", "mt5_ea:headway:6475712"),
        ("XAUUSD", "mt5_ea:exness:22"),
        ("EURUSD", "mt5_ea:headway:6475712"),
    }
    assert by_key[("XAUUSD", "mt5_ea:headway:6475712")]["total_closed_candles"] == 2
    assert by_key[("EURUSD", "mt5_ea:headway:6475712")]["total_closed_candles"] == 1
    assert all(item["chronological_integrity"] for item in report["datasets"])


def test_coverage_rejects_unsupported_timeframe():
    import pytest
    with pytest.raises(ValueError, match="timeframe"):
        get_market_data_coverage("TICK")

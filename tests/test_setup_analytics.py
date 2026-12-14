import sqlite3

import pytest

from app.services import setup_analytics
from app.services import setup_engine
from app.services import setup_lifecycle


@pytest.fixture
def analytics_database(tmp_path, monkeypatch):
    database = tmp_path / "setup-analytics.db"

    monkeypatch.setattr(
        setup_analytics,
        "DATABASE_PATH",
        database,
    )

    monkeypatch.setattr(
        setup_engine,
        "DATABASE_PATH",
        database,
    )
    monkeypatch.setattr(
        setup_lifecycle,
        "DB_PATH",
        database,
    )

    setup_engine.initialise_setup_schema()

    return database


def insert_setup(
    database,
    setup_id,
    symbol="EURUSD",
    timeframe="H1",
    status="PENDING",
    score=75,
):
    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            INSERT INTO kitt_research_setups (
                id, fingerprint, symbol, timeframe,
                direction, status, strategy_name,
                strategy_version, score, reasoning,
                created_at, expires_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                setup_id,
                f"fingerprint-{setup_id}",
                symbol,
                timeframe,
                "BUY",
                status,
                "KITT EMA Momentum Research",
                "1.0.0",
                score,
                "[]",
                "2026-01-01T00:00:00+00:00",
                "2027-01-01T00:00:00+00:00",
                "2026-01-01T00:00:00+00:00",
            ),
        )


def test_analytics_initialises_empty_database(analytics_database):
    result = setup_analytics.setup_analytics()

    assert result["total_setups"] == 0
    assert result["average_rule_score"] is None
    assert result["by_status"] == {}
    assert result["by_symbol"] == {}


def test_analytics_calculates_distribution(analytics_database):
    insert_setup(
        analytics_database,
        "one",
        score=80,
    )
    insert_setup(
        analytics_database,
        "two",
        score=60,
        status="ACTIVE",
    )
    insert_setup(
        analytics_database,
        "three",
        symbol="XAUUSD",
        timeframe="M15",
        score=40,
        status="WAIT",
    )

    result = setup_analytics.setup_analytics()

    # Legacy WAIT rows are purged before statistics are calculated.
    assert result["total_setups"] == 2
    assert result["average_rule_score"] == 70
    assert result["by_status"] == {
        "ACTIVE": 1,
        "PENDING": 1,
    }
    assert result["by_symbol"] == {"EURUSD": 2}
    assert result["by_timeframe"] == {"H1": 2}


def test_analytics_applies_symbol_filter(analytics_database):
    insert_setup(
        analytics_database,
        "eur",
        symbol="EURUSD",
    )
    insert_setup(
        analytics_database,
        "gold",
        symbol="XAUUSD",
    )

    result = setup_analytics.setup_analytics(
        symbol="XAUUSD"
    )

    assert result["total_setups"] == 1
    assert result["by_symbol"] == {"XAUUSD": 1}


def test_analytics_rejects_unsupported_symbol(analytics_database):
    with pytest.raises(ValueError, match="Unsupported instrument"):
        setup_analytics.setup_analytics(
            symbol="GBPUSD"
        )


def test_analytics_rejects_unsupported_timeframe(analytics_database):
    with pytest.raises(ValueError, match="Unsupported timeframe"):
        setup_analytics.setup_analytics(
            timeframe="M2"
        )
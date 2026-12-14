from app.db import database
from app.intelligence.research_schema import initialize_research_schema
from app.intelligence.backtest_schema import initialize_backtest_schema
from app.intelligence.research_backtest_schema import initialize_research_backtest_schema
from app.intelligence.research_comparison_schema import initialize_research_comparison_schema


def test_research_candidate_foreign_keys_are_valid_and_legacy_rows_are_backfilled(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "kitt.db"
    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", db_path)

    # Recreate the pre-migration candidate table and preserve an existing row.
    with database.get_connection() as connection:
        connection.execute("""
            CREATE TABLE strategy_candidates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                description TEXT,
                base_version TEXT NOT NULL,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                parameters_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'draft',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        connection.execute("""
            INSERT INTO strategy_candidates (
                name, base_version, symbol, timeframe, parameters_json,
                created_at, updated_at
            ) VALUES ('legacy', '1.0', 'XAUUSD', 'M5', '{}', 'now', 'now')
        """)

    initialize_research_schema()
    initialize_backtest_schema()
    initialize_research_backtest_schema()
    initialize_research_comparison_schema()

    with database.get_connection() as connection:
        candidate = connection.execute(
            "SELECT id, candidate_id FROM strategy_candidates"
        ).fetchone()
        assert candidate["candidate_id"] == str(candidate["id"])

        connection.execute("""
            INSERT INTO strategy_candidates (
                name, base_version, symbol, timeframe, parameters_json,
                created_at, updated_at
            ) VALUES ('new', '1.0', 'EURUSD', 'M5', '{}', 'now', 'now')
        """)
        created = connection.execute(
            "SELECT id, candidate_id FROM strategy_candidates WHERE name = 'new'"
        ).fetchone()
        assert created["candidate_id"] == str(created["id"])

        # SQLite raises "foreign key mismatch" here if any referenced parent
        # key is missing or is not UNIQUE/PRIMARY KEY.
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []

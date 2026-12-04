from app.db.database import get_connection


def initialize_research_backtest_schema():
    with get_connection() as connection:
        connection.executescript("""
        CREATE TABLE IF NOT EXISTS research_backtest_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            research_run_id TEXT NOT NULL UNIQUE,
            backtest_id TEXT NOT NULL,
            candidate_id TEXT,
            run_type TEXT NOT NULL,
            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            source TEXT NOT NULL,
            dataset_fingerprint TEXT NOT NULL,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            parameters_json TEXT NOT NULL,
            metrics_json TEXT NOT NULL,
            created_at TEXT NOT NULL,

            CHECK(run_type IN ('baseline', 'candidate')),

            FOREIGN KEY(backtest_id)
                REFERENCES historical_backtests(backtest_id)
                ON DELETE CASCADE,

            FOREIGN KEY(candidate_id)
                REFERENCES strategy_candidates(candidate_id)
        );

        CREATE INDEX IF NOT EXISTS idx_research_backtest_candidate
        ON research_backtest_runs(candidate_id, created_at);

        CREATE INDEX IF NOT EXISTS idx_research_backtest_dataset
        ON research_backtest_runs(dataset_fingerprint, run_type);
        """)

    return True


from app.db.database import get_connection


def initialize_research_comparison_schema():
    with get_connection() as connection:
        connection.executescript("""
        CREATE TABLE IF NOT EXISTS research_backtest_comparisons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            comparison_id TEXT NOT NULL UNIQUE,
            candidate_id TEXT NOT NULL,
            baseline_run_id TEXT NOT NULL,
            candidate_run_id TEXT NOT NULL,
            status TEXT NOT NULL,
            result_json TEXT NOT NULL,
            created_at TEXT NOT NULL,

            FOREIGN KEY(candidate_id)
                REFERENCES strategy_candidates(candidate_id),

            FOREIGN KEY(baseline_run_id)
                REFERENCES research_backtest_runs(research_run_id),

            FOREIGN KEY(candidate_run_id)
                REFERENCES research_backtest_runs(research_run_id)
        );

        CREATE INDEX IF NOT EXISTS idx_research_comparison_candidate
        ON research_backtest_comparisons(candidate_id, created_at);
        """)

    return True

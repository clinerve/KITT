from app.db.database import get_connection


def initialize_backtest_validation_schema():
    with get_connection() as connection:
        connection.executescript("""
        CREATE TABLE IF NOT EXISTS backtest_validation_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            validation_id TEXT NOT NULL UNIQUE,
            backtest_id TEXT NOT NULL,
            status TEXT NOT NULL,
            report_json TEXT NOT NULL,
            created_at TEXT NOT NULL,

            FOREIGN KEY(backtest_id)
                REFERENCES historical_backtests(backtest_id)
                ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_validation_backtest
        ON backtest_validation_reports(backtest_id, created_at);
        """)

    return True

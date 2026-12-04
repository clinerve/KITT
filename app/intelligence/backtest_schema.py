
from app.db.database import get_connection


def initialize_backtest_schema():
    with get_connection() as connection:
        connection.executescript("""
        CREATE TABLE IF NOT EXISTS historical_backtests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            backtest_id TEXT NOT NULL UNIQUE,
            engine_version TEXT NOT NULL,
            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            source TEXT NOT NULL,
            status TEXT NOT NULL,
            parameters_json TEXT NOT NULL,
            metrics_json TEXT NOT NULL,
            dataset_json TEXT NOT NULL,
            cost_assumptions_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS historical_backtest_trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trade_id TEXT NOT NULL UNIQUE,
            backtest_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            side TEXT NOT NULL,
            signal_timestamp TEXT NOT NULL,
            entry_timestamp TEXT NOT NULL,
            exit_timestamp TEXT NOT NULL,
            entry_price REAL NOT NULL,
            exit_price REAL NOT NULL,
            gross_pnl REAL NOT NULL,
            costs REAL NOT NULL,
            net_pnl REAL NOT NULL,
            exit_reason TEXT NOT NULL,
            trade_json TEXT NOT NULL,

            FOREIGN KEY(backtest_id)
                REFERENCES historical_backtests(backtest_id)
                ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_backtests_market
        ON historical_backtests(symbol, timeframe, created_at);

        CREATE INDEX IF NOT EXISTS idx_backtest_trades_run
        ON historical_backtest_trades(backtest_id);

        CREATE INDEX IF NOT EXISTS idx_backtest_trades_market
        ON historical_backtest_trades(symbol, timeframe, exit_timestamp);
        """)

    return True

import sqlite3
from pathlib import Path
from datetime import datetime, timezone
from contextlib import contextmanager
import json
from datetime import datetime, timezone

PROJECT_ROOT = Path(__file__).resolve().parents[2]

STORAGE_DIR = PROJECT_ROOT / "storage"
DATABASE_PATH = STORAGE_DIR / "kitt.db"


@contextmanager
def get_connection():
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(
        DATABASE_PATH,
        timeout=30
    )

    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 30000")

    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_database():
    with get_connection() as connection:
        # Set WAL once during database initialization, not on every connection.
        # Re-running journal_mode concurrently can itself acquire a schema lock.
        connection.execute("PRAGMA journal_mode = WAL")
        connection.executescript("""
        CREATE TABLE IF NOT EXISTS market_candles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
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
        );

        CREATE INDEX IF NOT EXISTS idx_candles_lookup
        ON market_candles(symbol, timeframe, timestamp);


        CREATE TABLE IF NOT EXISTS trading_signals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            direction TEXT NOT NULL,
            strategy_name TEXT NOT NULL,
            entry_price REAL,
            stop_loss REAL,
            take_profit REAL,
            confidence REAL,
            status TEXT NOT NULL DEFAULT 'generated',
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_signals_symbol
        ON trading_signals(symbol, created_at);


        CREATE TABLE IF NOT EXISTS paper_trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            signal_id INTEGER,
            symbol TEXT NOT NULL,
            direction TEXT NOT NULL,
            entry_price REAL NOT NULL,
            exit_price REAL,
            quantity REAL NOT NULL,
            spread REAL,
            simulated_slippage REAL,
            profit_loss REAL,
            status TEXT NOT NULL DEFAULT 'open',
            opened_at TEXT NOT NULL,
            closed_at TEXT,

            FOREIGN KEY(signal_id)
            REFERENCES trading_signals(id)
        );

        CREATE INDEX IF NOT EXISTS idx_paper_trades_status
        ON paper_trades(status);


        CREATE TABLE IF NOT EXISTS system_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT NOT NULL,
            severity TEXT NOT NULL,
            message TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_system_events_time
        ON system_events(created_at);
        """)

        # Additive migration: NULL means the provider did not declare finality.
        candle_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(market_candles)").fetchall()
        }
        if "is_closed" not in candle_columns:
            connection.execute("ALTER TABLE market_candles ADD COLUMN is_closed INTEGER")

    return True


def get_database_health():
    try:
        with get_connection() as connection:
            connection.execute("SELECT 1").fetchone()

        return {
            "database": "SQLite",
            "status": "healthy",
            "file_exists": DATABASE_PATH.exists(),
            "path": str(DATABASE_PATH)
        }

    except sqlite3.Error as error:
        return {
            "database": "SQLite",
            "status": "unhealthy",
            "error": str(error)
        }


def get_database_summary():
    tables = [
        "market_candles",
        "trading_signals",
        "paper_trades",
        "system_events"
    ]

    summary = {}

    with get_connection() as connection:
        for table in tables:
            result = connection.execute(
                f"SELECT COUNT(*) AS total FROM {table}"
            ).fetchone()

            summary[table] = result["total"]

    return {
        "database": "SQLite",
        "tables": summary,
        "total_records": sum(summary.values())
    }


def record_system_event(
    event_type,
    severity,
    message
):
    timestamp = datetime.now(
        timezone.utc
    ).isoformat()

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO system_events (
                event_type,
                severity,
                message,
                created_at
            )
            VALUES (?, ?, ?, ?)
            """,
            (
                event_type,
                severity,
                message,
                timestamp
            )
        )

def record_risk_assessment(
    symbol: str,
    timeframe: str,
    assessment: dict,
):
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)

    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS risk_assessments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                decision TEXT NOT NULL,
                signal TEXT NOT NULL,
                assessment_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

        connection.execute("""
            INSERT INTO risk_assessments (
                symbol,
                timeframe,
                decision,
                signal,
                assessment_json,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            symbol,
            timeframe,
            assessment.get("decision", "unknown"),
            assessment.get("signal", "no_signal"),
            json.dumps(assessment),
            datetime.now(timezone.utc).isoformat(),
        ))

   
def get_risk_assessment_history(limit: int = 50):
    limit = max(1, min(limit, 500))

    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS risk_assessments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                decision TEXT NOT NULL,
                signal TEXT NOT NULL,
                assessment_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

        rows = connection.execute("""
            SELECT
                id,
                symbol,
                timeframe,
                decision,
                signal,
                created_at
            FROM risk_assessments
            ORDER BY id DESC
            LIMIT ?
        """, (limit,)).fetchall()

    return [dict(row) for row in rows]

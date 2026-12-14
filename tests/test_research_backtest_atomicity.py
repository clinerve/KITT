import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

import pytest

from app.services import backtest, research_backtest


def test_research_insert_failure_rolls_back_backtest_and_trades(
    monkeypatch, tmp_path
):
    database_path = tmp_path / "research-atomicity.sqlite3"

    def connection_manager():
        @contextmanager
        def manager():
            connection = sqlite3.connect(database_path)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            try:
                yield connection
                connection.commit()
            except Exception:
                connection.rollback()
                raise
            finally:
                connection.close()

        return manager()

    with connection_manager() as connection:
        connection.executescript(
            """
            CREATE TABLE historical_backtests (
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

            CREATE TABLE historical_backtest_trades (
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

            CREATE TABLE research_backtest_runs (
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
                    ON DELETE CASCADE
            );

            CREATE TRIGGER reject_research_run
            BEFORE INSERT ON research_backtest_runs
            BEGIN
                SELECT RAISE(ABORT, 'forced research insert failure');
            END;
            """
        )

    candles = [
        {
            "timestamp": "2026-01-01T00:00:00+00:00",
            "open": 1.1,
            "high": 1.102,
            "low": 1.099,
            "close": 1.101,
            "volume": 100,
            "source": "unit-test",
        },
        {
            "timestamp": "2026-01-01T00:01:00+00:00",
            "open": 1.101,
            "high": 1.103,
            "low": 1.1,
            "close": 1.102,
            "volume": 120,
            "source": "unit-test",
        },
    ]

    trade = {
        "trade_id": "trade-atomicity-test",
        "symbol": "EURUSD",
        "timeframe": "M1",
        "side": "long",
        "signal_timestamp": candles[0]["timestamp"],
        "entry_timestamp": candles[0]["timestamp"],
        "exit_timestamp": candles[1]["timestamp"],
        "entry_price": 1.1,
        "exit_price": 1.102,
        "gross_pnl": 2.0,
        "costs": 0.2,
        "net_pnl": 1.8,
        "exit_reason": "target",
    }

    monkeypatch.setattr(
        research_backtest,
        "get_connection",
        connection_manager,
    )
    monkeypatch.setattr(
        research_backtest,
        "load_candles",
        lambda **kwargs: {
            "candles": candles,
            "source": "unit-test",
            "available_sources": ["unit-test"],
        },
    )
    monkeypatch.setattr(
        backtest,
        "run_historical_backtest",
        lambda **kwargs: {
            "backtest_id": "backtest-atomicity-test",
            "engine_version": "test",
            "symbol": "EURUSD",
            "timeframe": "M1",
            "source": "unit-test",
            "status": "completed",
            "parameters": {},
            "metrics": {"trade_count": 1},
            "dataset": {
                "period_start": candles[0]["timestamp"],
                "period_end": candles[-1]["timestamp"],
            },
            "cost_assumptions": {},
            "created_at": datetime.now(timezone.utc).isoformat(),
            "trades": [trade],
        },
    )

    with pytest.raises(
        sqlite3.IntegrityError,
        match="forced research insert failure",
    ):
        research_backtest.run_research_backtest(
            symbol="EURUSD",
            timeframe="M1",
            source="unit-test",
            run_type="baseline",
            limit=500,
        )

    with connection_manager() as connection:
        backtests = connection.execute(
            "SELECT COUNT(*) FROM historical_backtests"
        ).fetchone()[0]
        trades = connection.execute(
            "SELECT COUNT(*) FROM historical_backtest_trades"
        ).fetchone()[0]
        research_runs = connection.execute(
            "SELECT COUNT(*) FROM research_backtest_runs"
        ).fetchone()[0]
        foreign_key_errors = connection.execute(
            "PRAGMA foreign_key_check"
        ).fetchall()

    assert backtests == 0
    assert trades == 0
    assert research_runs == 0
    assert foreign_key_errors == []

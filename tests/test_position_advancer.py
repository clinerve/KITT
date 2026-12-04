
import sqlite3
from contextlib import contextmanager

import pytest

from app.execution import schema, position_advancer


@pytest.fixture
def execution_database(tmp_path, monkeypatch):
    path = tmp_path / "position_advancer.db"

    @contextmanager
    def connection():
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")

        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    monkeypatch.setattr(schema, "get_connection", connection)
    monkeypatch.setattr(position_advancer, "get_connection", connection)

    schema.initialize_execution_schema()

    with connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO execution_orders (
                client_order_id,
                symbol,
                timeframe,
                side,
                order_type,
                quantity,
                source,
                stop_loss,
                take_profit,
                status,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "test-order-1",
                "EURUSD",
                "H1",
                "long",
                "market",
                1.0,
                "test-source",
                1.0990,
                1.1020,
                "filled",
                "2026-01-01T00:00:00+00:00",
                "2026-01-01T00:00:00+00:00",
            ),
        )

        order_id = cursor.lastrowid

        conn.execute(
            """
            INSERT INTO execution_fills (
                order_id,
                fill_price,
                quantity,
                spread,
                slippage,
                candle_timestamp,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order_id,
                1.10008,
                1.0,
                0.00012,
                0.00002,
                "2026-01-01T00:00:00+00:00",
                "2026-01-01T00:00:00+00:00",
            ),
        )

        conn.execute(
            """
            INSERT INTO execution_positions (
                order_id,
                symbol,
                timeframe,
                side,
                quantity,
                entry_price,
                stop_loss,
                take_profit,
                status,
                opened_at,
                closed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order_id,
                "EURUSD",
                "H1",
                "long",
                1.0,
                1.10008,
                1.0990,
                1.1020,
                "open",
                "2026-01-01T00:00:00+00:00",
                None,
            ),
        )

    return connection


def test_position_advancement_closes_and_persists_trade(
    execution_database,
    monkeypatch,
):
    candles = [
        {
            "timestamp": "2026-01-01T00:00:00+00:00",
            "open": 1.1000,
            "high": 1.1010,
            "low": 1.0995,
            "close": 1.1005,
        },
        {
            "timestamp": "2026-01-01T01:00:00+00:00",
            "open": 1.1005,
            "high": 1.1030,
            "low": 1.1010,
            "close": 1.1025,
        },
    ]

    monkeypatch.setattr(
        position_advancer,
        "load_candles",
        lambda **kwargs: {
            "candles": candles,
            "source": "test-source",
        },
    )

    result = position_advancer.advance_open_positions()

    assert result["positions_scanned"] == 1
    assert result["positions_closed"] == 1
    assert result["errors"] == 0

    with execution_database() as conn:
        position = conn.execute(
            "SELECT * FROM execution_positions"
        ).fetchone()

        trade = conn.execute(
            "SELECT * FROM execution_trades"
        ).fetchone()

    assert position["status"] == "closed"
    assert trade is not None
    assert trade["symbol"] == "EURUSD"
    assert trade["timeframe"] == "H1"
    assert trade["side"] == "long"
    assert trade["quantity"] == 1.0
    assert trade["exit_reason"] == "take_profit"

    assert trade["net_pnl"] == pytest.approx(
        trade["gross_pnl"] - trade["costs"]
    )


def test_position_remains_open_when_no_exit_level_is_hit(
    execution_database,
    monkeypatch,
):
    candles = [
        {
            "timestamp": "2026-01-01T01:00:00+00:00",
            "open": 1.1005,
            "high": 1.1010,
            "low": 1.1000,
            "close": 1.1005,
        },
    ]

    monkeypatch.setattr(
        position_advancer,
        "load_candles",
        lambda **kwargs: {
            "candles": candles,
            "source": "test-source",
        },
    )

    result = position_advancer.advance_open_positions()

    assert result["positions_unchanged"] == 1
    assert result["positions_closed"] == 0

    with execution_database() as conn:
        position = conn.execute(
            "SELECT status FROM execution_positions"
        ).fetchone()

        trades = conn.execute(
            "SELECT COUNT(*) AS total FROM execution_trades"
        ).fetchone()["total"]

    assert position["status"] == "open"
    assert trades == 0


def test_entry_candle_is_not_reprocessed(
    execution_database,
    monkeypatch,
):
    candles = [
        {
            "timestamp": "2026-01-01T00:00:00+00:00",
            "open": 1.1000,
            "high": 1.1030,
            "low": 1.0980,
            "close": 1.1010,
        },
    ]

    monkeypatch.setattr(
        position_advancer,
        "load_candles",
        lambda **kwargs: {
            "candles": candles,
            "source": "test-source",
        },
    )

    result = position_advancer.advance_open_positions()

    assert result["positions_closed"] == 0
    assert result["positions_unchanged"] == 1


def test_stop_loss_has_priority_over_target():
    result = position_advancer._exit_reason(
        {
            "side": "long",
            "stop_loss": 1.0990,
            "take_profit": 1.1020,
        },
        {
            "high": 1.1030,
            "low": 1.0980,
        },
    )

    assert result == "stop_loss"


def test_invalid_limits_are_rejected():
    with pytest.raises(ValueError):
        position_advancer.advance_open_positions(limit=0)

    with pytest.raises(ValueError):
        position_advancer.advance_open_positions(candle_limit=1)

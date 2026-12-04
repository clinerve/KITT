
import sqlite3
from contextlib import contextmanager

import pytest

from app.execution import schema
from app.services import execution


@pytest.fixture
def execution_database(tmp_path, monkeypatch):
    path = tmp_path / "execution_service.db"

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
    monkeypatch.setattr(execution, "get_connection", connection)

    schema.initialize_execution_schema()

    return connection


def test_empty_execution_queries(execution_database):
    assert execution.get_execution_orders() == []
    assert execution.get_execution_positions() == []
    assert execution.get_execution_positions("open") == []
    assert execution.get_execution_trades() == []

    result = execution.get_execution_performance()

    assert result["simulation_mode"] == "historical_paper"
    assert result["performance"]["trade_count"] == 0


def test_invalid_position_filter_is_rejected(execution_database):
    with pytest.raises(ValueError):
        execution.get_execution_positions("pending")

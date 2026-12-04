import sqlite3
from contextlib import contextmanager

from app.execution import schema


def test_execution_schema_initializes(
    tmp_path,
    monkeypatch,
):
    database_path = tmp_path / "execution_test.db"

    @contextmanager
    def temporary_connection():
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

    monkeypatch.setattr(
        schema,
        "get_connection",
        temporary_connection,
    )

    assert schema.initialize_execution_schema() is True

    # Initialization must be idempotent.
    assert schema.initialize_execution_schema() is True

    with temporary_connection() as connection:
        tables = {
            row["name"]
            for row in connection.execute("""
                SELECT name
                FROM sqlite_master
                WHERE type = 'table'
            """).fetchall()
        }

    assert "execution_orders" in tables
    assert "execution_fills" in tables
    assert "execution_positions" in tables
    assert "execution_trades" in tables
    assert "execution_schema_version" in tables

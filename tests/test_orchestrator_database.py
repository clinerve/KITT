
from app.services import orchestrator


def test_orchestrator_initialises_database_at_configured_path(
    tmp_path,
    monkeypatch,
):
    database = tmp_path / "storage" / "kitt.db"

    monkeypatch.setattr(
        orchestrator,
        "DB_PATH",
        database,
    )

    orchestrator.initialise_orchestrator()

    assert database.exists()

    with orchestrator._connect() as conn:
        result = conn.execute("""
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
              AND name = 'kitt_orchestration_runs'
        """).fetchone()

    assert result is not None


def test_orchestrator_connection_uses_expected_database(
    tmp_path,
    monkeypatch,
):
    database = tmp_path / "isolated-kitt.db"

    monkeypatch.setattr(
        orchestrator,
        "DB_PATH",
        database,
    )

    with orchestrator._connect() as conn:
        conn.execute("""
            CREATE TABLE connection_test (
                id INTEGER PRIMARY KEY
            )
        """)

    assert database.exists()

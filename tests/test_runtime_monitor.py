
import sqlite3

from app.services import runtime_monitor


def test_runtime_report_contains_all_components(
    tmp_path,
    monkeypatch,
):
    database = tmp_path / "kitt.db"

    monkeypatch.setattr(
        runtime_monitor,
        "DB_PATH",
        database,
    )

    monkeypatch.setattr(
        runtime_monitor,
        "_feed_check",
        lambda: {"status": "not_configured"},
    )

    report = runtime_monitor.get_runtime_report()

    assert report["system"] == "KITT"
    assert "database" in report["modules"]
    assert "market_feed" in report["modules"]
    assert "research_setups" in report["modules"]
    assert "demo_simulation" in report["modules"]
    assert "activity_centre" in report["modules"]
    assert "orchestration" in report["modules"]
    assert "research_jobs" in report["modules"]
    assert "research_workers" in report["modules"]

    assert report["execution_policy"]["broker_order_execution"] is False


def test_database_check_reports_healthy(
    tmp_path,
    monkeypatch,
):
    database = tmp_path / "kitt.db"

    monkeypatch.setattr(
        runtime_monitor,
        "DB_PATH",
        database,
    )

    result = runtime_monitor._database_check()

    assert result["status"] == "healthy"
    assert result["database"] == "SQLite"
    assert result["latency_ms"] >= 0


def test_schema_check_reports_missing_tables(
    tmp_path,
    monkeypatch,
):
    database = tmp_path / "kitt.db"

    monkeypatch.setattr(
        runtime_monitor,
        "DB_PATH",
        database,
    )

    sqlite3.connect(database).close()

    result = runtime_monitor._schema_check(
        "demo_simulation",
        (
            "kitt_demo_accounts",
            "kitt_demo_positions",
        ),
    )

    assert result["status"] == "not_configured"
    assert len(result["missing_tables"]) == 2


def test_schema_check_detects_partial_initialisation(
    tmp_path,
    monkeypatch,
):
    database = tmp_path / "kitt.db"

    monkeypatch.setattr(
        runtime_monitor,
        "DB_PATH",
        database,
    )

    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            CREATE TABLE kitt_demo_accounts (
                id TEXT PRIMARY KEY
            )
            """
        )

    result = runtime_monitor._schema_check(
        "demo_simulation",
        (
            "kitt_demo_accounts",
            "kitt_demo_positions",
        ),
    )

    assert result["status"] == "warning"
    assert "kitt_demo_accounts" in result["available_tables"]
    assert "kitt_demo_positions" in result["missing_tables"]


def test_schema_check_detects_complete_initialisation(
    tmp_path,
    monkeypatch,
):
    database = tmp_path / "kitt.db"

    monkeypatch.setattr(
        runtime_monitor,
        "DB_PATH",
        database,
    )

    with sqlite3.connect(database) as conn:
        conn.execute(
            "CREATE TABLE kitt_demo_accounts (id TEXT PRIMARY KEY)"
        )
        conn.execute(
            "CREATE TABLE kitt_demo_positions (id TEXT PRIMARY KEY)"
        )
        conn.execute(
            "CREATE TABLE kitt_demo_ledger (id INTEGER PRIMARY KEY)"
        )

    result = runtime_monitor._schema_check(
        "demo_simulation",
        (
            "kitt_demo_accounts",
            "kitt_demo_positions",
            "kitt_demo_ledger",
        ),
    )

    assert result["status"] == "healthy"
    assert result["missing_tables"] == []



def test_runtime_report_includes_worker_lifecycle(monkeypatch):
    monkeypatch.setattr(runtime_monitor, "_database_check", lambda: {"status": "healthy"})
    monkeypatch.setattr(runtime_monitor, "_feed_check", lambda: {"status": "not_configured"})
    monkeypatch.setattr(runtime_monitor, "_schema_check", lambda *args: {"status": "healthy"})
    monkeypatch.setattr(runtime_monitor.research_worker_manager, "status", lambda: {
        "running": True, "active_threads": 2, "worker_count": 2,
        "jobs_claimed": 4, "jobs_completed": 3, "jobs_failed": 1,
        "research_only": True, "broker_orders_enabled": False,
    })
    result = runtime_monitor.get_runtime_report()
    assert result["modules"]["research_workers"]["status"] == "healthy"
    assert result["modules"]["research_workers"]["active_threads"] == 2
    assert result["execution_policy"]["broker_order_execution"] is False

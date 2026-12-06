import pytest

from app.db import database
from app.services import research_workers


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "workers.db")
    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)
    research_workers.initialize_worker_registry_schema()


def test_register_worker_is_idempotent_and_online(isolated_db):
    first = research_workers.register_research_worker("worker-a", 123, "host-a")
    second = research_workers.register_research_worker("worker-a", 123, "host-a")
    assert first["worker_id"] == second["worker_id"]
    assert research_workers.list_research_workers()["online"] == 1


def test_worker_heartbeat_updates_registered_worker(isolated_db):
    research_workers.register_research_worker("worker-a", 123, "host-a")
    result = research_workers.heartbeat_research_worker("worker-a")
    assert result["renewed"] is True


def test_heartbeat_rejects_unknown_or_offline_worker(isolated_db):
    with pytest.raises(ValueError, match="not registered"):
        research_workers.heartbeat_research_worker("missing")


def test_clean_shutdown_marks_worker_offline(isolated_db):
    research_workers.register_research_worker("worker-a", 123, "host-a")
    assert research_workers.mark_research_worker_offline("worker-a")["status"] == "offline"
    assert research_workers.list_research_workers()["offline"] == 1


def test_stale_worker_detection_is_durable(isolated_db):
    research_workers.register_research_worker("worker-a", 123, "host-a")
    with database.get_connection() as connection:
        connection.execute(
            "UPDATE research_workers SET last_heartbeat_at = '2000-01-01T00:00:00+00:00' WHERE worker_id = 'worker-a'"
        )
    report = research_workers.list_research_workers(stale_after_seconds=15)
    assert report["stale"] == 1
    assert report["items"][0]["status"] == "stale"


def test_worker_registry_rejects_unsafe_staleness_window(isolated_db):
    with pytest.raises(ValueError, match="stale_after_seconds"):
        research_workers.list_research_workers(1)

def test_stale_worker_can_recover_when_heartbeat_resumes(isolated_db):
    research_workers.register_research_worker("worker-a", 123, "host-a")
    with database.get_connection() as connection:
        connection.execute(
            "UPDATE research_workers SET last_heartbeat_at = '2000-01-01T00:00:00+00:00' WHERE worker_id = 'worker-a'"
        )
    assert research_workers.list_research_workers(stale_after_seconds=15)["stale"] == 1
    research_workers.heartbeat_research_worker("worker-a")
    report = research_workers.list_research_workers(stale_after_seconds=15)
    assert report["online"] == 1
    assert report["stale"] == 0



def test_worker_event_history_is_persisted_and_filterable(isolated_db):
    research_workers.register_research_worker("worker-a", 123, "host-a")
    research_workers.record_research_worker_event("worker-a", "job_recovered", {"job_id": "j-1"})
    research_workers.record_research_worker_event("worker-b", "diagnostic", {}, "warning")
    report = research_workers.list_research_worker_events("worker-a")
    assert len(report["items"]) == 2
    assert report["items"][0]["event_type"] == "job_recovered"
    assert report["items"][0]["details"]["job_id"] == "j-1"


def test_reconciliation_reports_stale_worker_job_ownership(isolated_db):
    from app.services import research_jobs
    research_jobs.initialize_research_jobs_schema()
    research_workers.register_research_worker("worker-a", 123, "host-a")
    job = research_jobs.create_research_job("EURUSD")
    claim = research_jobs.claim_research_job(job["job_id"], worker_id="worker-a")
    with database.get_connection() as connection:
        connection.execute("UPDATE research_workers SET status='offline' WHERE worker_id='worker-a'")
        connection.execute("UPDATE research_jobs SET lease_expires_at='2000-01-01T00:00:00+00:00' WHERE job_id=?", (job["job_id"],))
    report = research_workers.reconcile_research_workers()
    assert report["stranded_worker_jobs"][0]["worker_id"] == "worker-a"
    assert report["recoverable_expired_jobs"] == 1

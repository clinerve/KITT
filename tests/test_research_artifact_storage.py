from app.db import database
from app.services import research_jobs
from app.services import research_phase_artifacts as artifacts
from app.services import research_artifact_storage as storage


def _setup(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "storage.db")
    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)
    research_jobs.initialize_research_jobs_schema()
    artifacts.initialize_phase_artifacts_schema()


def test_storage_report_is_empty_and_non_destructive(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    report = storage.get_research_artifact_storage_report()
    assert report["artifact_count"] == 0
    assert report["payload_bytes"] == 0
    assert report["destructive_cleanup_enabled"] is False


def test_storage_report_groups_by_job_phase_and_attempt(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    job = research_jobs.create_research_job("EURUSD", "H1", 300)
    claim = research_jobs.claim_research_job(job["job_id"], worker_id="storage-worker")
    artifacts.save_research_phase_artifact(
        job["job_id"], claim["lease_token"], "market_data",
        {"sample": "market"}, worker_id="storage-worker",
    )
    report = storage.get_research_artifact_storage_report()
    assert report["artifact_count"] == 1
    assert report["job_count"] == 1
    assert report["jobs"][0]["attempt_count"] == 1
    assert report["jobs"][0]["phases"]["market_data"]["artifact_count"] == 1
    assert report["payload_bytes"] > 0


def test_storage_report_job_scope_and_missing_job(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    job = research_jobs.create_research_job("XAUUSD", "M15", 100)
    report = storage.get_research_artifact_storage_report(job["job_id"])
    assert report["scope"] == "job"
    assert report["job_count"] == 0
    assert storage.get_research_artifact_storage_report("missing") is None

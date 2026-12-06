from app.db import database
from app.services import research_jobs
from app.services import research_phase_artifacts as artifacts
from app.services import research_recovery_analytics as analytics


def _setup(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "analytics.db")
    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)
    research_jobs.initialize_research_jobs_schema()
    artifacts.initialize_phase_artifacts_schema()


def test_recovery_analytics_returns_empty_report(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    report = analytics.get_research_recovery_analytics()
    assert report["observed_attempts"] == 0
    assert report["observed_recoveries"] == 0
    assert report["jobs"] == []
    assert report["has_more_records"] is False


def test_recovery_analytics_aggregates_attempt_recovery_and_artifact_data(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    job = research_jobs.create_research_job("EURUSD", "H1", 300)
    claim = research_jobs.claim_research_job(job["job_id"], worker_id="analytics-worker")
    artifacts.save_research_phase_artifact(
        job["job_id"], claim["lease_token"], "market_data",
        {"sample": "data"}, worker_id="analytics-worker",
    )
    with database.get_connection() as connection:
        connection.execute(
            """INSERT INTO research_job_attempts (
                job_id, attempt_number, status, worker_id, started_at, finished_at,
                checkpoint_json
            ) VALUES (?, 1, 'failed', 'analytics-worker', '2026-01-01T00:00:00+00:00',
                      '2026-01-01T00:01:00+00:00', '{}')""",
            (job["job_id"],),
        )
        connection.execute(
            """INSERT INTO research_job_recoveries (
                job_id, attempt_number, recovery_number, previous_worker_id,
                outcome, recovered_at
            ) VALUES (?, 1, 1, 'analytics-worker', 'requeued', '2026-01-01T00:02:00+00:00')""",
            (job["job_id"],),
        )
        connection.execute(
            """INSERT INTO research_job_checkpoint_events (
                job_id, attempt_number, worker_id, event_type, reason, created_at
            ) VALUES (?, 1, 'analytics-worker', 'checkpoint_rejected', 'test',
                      '2026-01-01T00:03:00+00:00')""",
            (job["job_id"],),
        )
    report = analytics.get_research_recovery_analytics(job["job_id"])
    assert report["attempt_statuses"] == {"failed": 1}
    assert report["recovery_outcomes"] == {"requeued": 1}
    assert report["checkpoint_event_types"] == {"checkpoint_rejected": 1}
    assert report["jobs"][0]["phase_artifacts"] == {"market_data": 1}
    assert report["jobs"][0]["checkpoint_event_count"] == 1


def test_recovery_analytics_validates_limit_and_job_scope(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    assert analytics.get_research_recovery_analytics("missing") is None
    try:
        analytics.get_research_recovery_analytics(limit=0)
    except ValueError as exc:
        assert "limit" in str(exc)
    else:
        raise AssertionError("Invalid limit was accepted")


def test_recovery_analytics_reports_bounded_truncation(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    job = research_jobs.create_research_job("EURUSD")
    with database.get_connection() as connection:
        for attempt in (1, 2):
            connection.execute(
                """INSERT INTO research_job_attempts (
                    job_id, attempt_number, status, started_at
                ) VALUES (?, ?, 'failed', ?)""",
                (job["job_id"], attempt, f"2026-01-01T00:0{attempt}:00+00:00"),
            )
            connection.execute(
                """INSERT INTO research_job_recoveries (
                    job_id, attempt_number, recovery_number, outcome, recovered_at
                ) VALUES (?, ?, ?, 'retry_wait', ?)""",
                (job["job_id"], attempt, attempt, f"2026-01-01T00:0{attempt}:00+00:00"),
            )
            connection.execute(
                """INSERT INTO research_job_checkpoint_events (
                    job_id, attempt_number, event_type, created_at
                ) VALUES (?, ?, 'checkpoint_saved', ?)""",
                (job["job_id"], attempt, f"2026-01-01T00:0{attempt}:00+00:00"),
            )
    report = analytics.get_research_recovery_analytics(job["job_id"], limit=1)
    assert report["observed_attempts"] == 1
    assert report["observed_recoveries"] == 1
    assert report["observed_checkpoint_events"] == 2
    assert report["truncation"] == {
        "attempts": True, "recoveries": True, "checkpoint_events": False,
    }
    assert report["has_more_records"] is True
    assert report["jobs"][0]["attempt_count"] == 1
    assert report["jobs"][0]["recovery_count"] == 1

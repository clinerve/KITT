import pytest

from app.db import database
from app.services import research_jobs


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    path = tmp_path / "kitt-jobs.db"
    monkeypatch.setattr(database, "DATABASE_PATH", path)
    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)
    research_jobs.initialize_research_jobs_schema()
    return path


def test_create_job_is_idempotent_and_rejects_key_reuse(isolated_db):
    first = research_jobs.create_research_job("eurusd", "h1", 300, "request-1")
    again = research_jobs.create_research_job("EURUSD", "H1", 300, "request-1")
    assert first["job_id"] == again["job_id"]
    assert again["deduplicated"] is True
    with pytest.raises(ValueError, match="different job request"):
        research_jobs.create_research_job("XAUUSD", "H1", 300, "request-1")


def test_job_claim_is_atomic_and_creates_attempt(isolated_db):
    job = research_jobs.create_research_job("EURUSD")
    claim = research_jobs.claim_research_job(job["job_id"])
    assert claim["status"] == "running"
    assert claim["attempts"] == 1
    assert research_jobs.claim_research_job(job["job_id"]) is None
    detail = research_jobs.get_research_job(job["job_id"])
    assert len(detail["attempt_history"]) == 1


def test_checkpoint_requires_current_lease(isolated_db):
    job = research_jobs.create_research_job("EURUSD")
    claim = research_jobs.claim_research_job(job["job_id"])
    saved = research_jobs.save_research_job_checkpoint(
        job["job_id"], claim["lease_token"], {"phase": "data_validation"}
    )
    assert saved["checkpoint_saved"] is True
    with pytest.raises(ValueError, match="lease"):
        research_jobs.save_research_job_checkpoint(job["job_id"], "wrong", {})


def test_failure_uses_bounded_retry_then_terminal_failure(isolated_db):
    job = research_jobs.create_research_job("EURUSD", max_attempts=2)
    first = research_jobs.claim_research_job(job["job_id"])
    retry = research_jobs.fail_research_job(
        job["job_id"], first["lease_token"], "temporary", True, 1
    )
    assert retry["status"] == "retry_wait"
    with database.get_connection() as connection:
        connection.execute(
            "UPDATE research_jobs SET available_at = '2000-01-01T00:00:00+00:00' WHERE job_id = ?",
            (job["job_id"],),
        )
    second = research_jobs.claim_research_job(job["job_id"])
    assert second["attempts"] == 2
    terminal = research_jobs.fail_research_job(
        job["job_id"], second["lease_token"], "persistent", True, 1
    )
    assert terminal["status"] == "failed"
    assert len(research_jobs.get_research_job(job["job_id"])["attempt_history"]) == 2


def test_cancel_queued_and_running_jobs(isolated_db):
    queued = research_jobs.create_research_job("EURUSD")
    assert research_jobs.cancel_research_job(queued["job_id"])["status"] == "cancelled"
    running = research_jobs.create_research_job("XAUUSD")
    claim = research_jobs.claim_research_job(running["job_id"])
    result = research_jobs.cancel_research_job(running["job_id"])
    assert result["cancel_requested"] is True
    completed = research_jobs.complete_research_job(
        running["job_id"], claim["lease_token"], {"status": "completed"}
    )
    assert completed["status"] == "cancelled"


def test_expired_worker_lease_is_recovered(isolated_db):
    job = research_jobs.create_research_job("EURUSD", max_attempts=2)
    research_jobs.claim_research_job(job["job_id"], lease_seconds=30)
    with database.get_connection() as connection:
        connection.execute(
            "UPDATE research_jobs SET lease_expires_at = '2000-01-01T00:00:00+00:00' WHERE job_id = ?",
            (job["job_id"],),
        )
    result = research_jobs.recover_stale_research_jobs()
    assert result["recovered_for_retry"] == 1
    assert research_jobs.get_research_job(job["job_id"])["status"] == "retry_wait"


def test_lease_heartbeat_extends_only_a_live_lease(isolated_db):
    job = research_jobs.create_research_job("EURUSD")
    claim = research_jobs.claim_research_job(job["job_id"], lease_seconds=60)
    renewed = research_jobs.renew_research_job_lease(job["job_id"], claim["lease_token"], 120)
    assert renewed["renewed"] is True
    assert renewed["lease_expires_at"] > claim["lease_expires_at"]


def test_expired_lease_cannot_write_checkpoint_or_complete(isolated_db):
    job = research_jobs.create_research_job("EURUSD")
    claim = research_jobs.claim_research_job(job["job_id"])
    with database.get_connection() as connection:
        connection.execute("UPDATE research_jobs SET lease_expires_at = '2000-01-01T00:00:00+00:00' WHERE job_id = ?", (job["job_id"],))
    with pytest.raises(ValueError, match="lease"):
        research_jobs.save_research_job_checkpoint(job["job_id"], claim["lease_token"], {})
    with pytest.raises(ValueError, match="lease"):
        research_jobs.complete_research_job(job["job_id"], claim["lease_token"], {})


def test_retry_delay_uses_bounded_exponential_backoff(isolated_db):
    from datetime import datetime
    job = research_jobs.create_research_job("EURUSD", max_attempts=3)
    claim = research_jobs.claim_research_job(job["job_id"])
    result = research_jobs.fail_research_job(job["job_id"], claim["lease_token"], "temporary provider timeout")
    assert result["status"] == "retry_wait"
    detail = research_jobs.get_research_job(job["job_id"])
    delay = (datetime.fromisoformat(detail["available_at"]) - datetime.fromisoformat(detail["updated_at"])).total_seconds()
    assert 14 <= delay <= 16


def test_permanent_failure_is_not_retried(isolated_db):
    job = research_jobs.create_research_job("EURUSD", max_attempts=4)
    claim = research_jobs.claim_research_job(job["job_id"])
    result = research_jobs.fail_research_job(job["job_id"], claim["lease_token"], "Unsupported research instrument.")
    assert result["status"] == "failed"


def test_job_metrics_report_queue_and_attempt_counts(isolated_db):
    research_jobs.create_research_job("EURUSD")
    running = research_jobs.create_research_job("XAUUSD")
    research_jobs.claim_research_job(running["job_id"])
    metrics = research_jobs.get_research_job_metrics()
    assert metrics["total_jobs"] == 2
    assert metrics["waiting_jobs"] == 1
    assert metrics["active_jobs"] == 1
    assert metrics["attempts_total"] == 1
    assert metrics["research_only"] is True
    assert metrics["broker_orders_enabled"] is False


def test_worker_identity_is_persisted_and_enforced(isolated_db):
    job = research_jobs.create_research_job("EURUSD")
    claim = research_jobs.claim_research_job(job["job_id"], worker_id="worker-a")
    detail = research_jobs.get_research_job(job["job_id"])
    assert detail["worker_id"] == "worker-a"
    assert detail["attempt_history"][0]["worker_id"] == "worker-a"
    with pytest.raises(ValueError, match="lease"):
        research_jobs.renew_research_job_lease(job["job_id"], claim["lease_token"], 120, worker_id="worker-b")
    assert research_jobs.renew_research_job_lease(job["job_id"], claim["lease_token"], 120, worker_id="worker-a")["renewed"]


def test_wrong_worker_cannot_complete_or_fail_job(isolated_db):
    job = research_jobs.create_research_job("EURUSD")
    claim = research_jobs.claim_research_job(job["job_id"], worker_id="worker-a")
    with pytest.raises(ValueError, match="lease"):
        research_jobs.complete_research_job(job["job_id"], claim["lease_token"], {"ok": True}, worker_id="worker-b")
    with pytest.raises(ValueError, match="lease"):
        research_jobs.fail_research_job(job["job_id"], claim["lease_token"], "temporary", worker_id="worker-b")
    assert research_jobs.complete_research_job(job["job_id"], claim["lease_token"], {"ok": True}, worker_id="worker-a")["status"] == "completed"


def test_worker_identity_columns_are_migrated(isolated_db):
    research_jobs.initialize_research_jobs_schema()
    with database.get_connection() as connection:
        job_columns = {row[1] for row in connection.execute("PRAGMA table_info(research_jobs)")}
        attempt_columns = {row[1] for row in connection.execute("PRAGMA table_info(research_job_attempts)")}
    assert "worker_id" in job_columns
    assert "worker_id" in attempt_columns


def test_wrong_worker_cannot_write_checkpoint(isolated_db):
    job = research_jobs.create_research_job("EURUSD")
    claim = research_jobs.claim_research_job(job["job_id"], worker_id="worker-a")
    with pytest.raises(ValueError, match="lease"):
        research_jobs.save_research_job_checkpoint(job["job_id"], claim["lease_token"], {"phase": "market_data"}, worker_id="worker-b")
    assert research_jobs.save_research_job_checkpoint(job["job_id"], claim["lease_token"], {"phase": "market_data"}, worker_id="worker-a")["checkpoint_saved"]


def test_attempt_history_exposes_claiming_worker(isolated_db):
    job = research_jobs.create_research_job("EURUSD")
    research_jobs.claim_research_job(job["job_id"], worker_id="worker-z")
    detail = research_jobs.get_research_job(job["job_id"])
    assert detail["attempt_history"][0]["worker_id"] == "worker-z"



def test_recovery_is_audited_and_delays_retry(isolated_db):
    job = research_jobs.create_research_job("EURUSD", max_attempts=3)
    research_jobs.claim_research_job(job["job_id"], worker_id="worker-old")
    with database.get_connection() as connection:
        connection.execute("UPDATE research_jobs SET lease_expires_at = '2000-01-01T00:00:00+00:00' WHERE job_id = ?", (job["job_id"],))
    result = research_jobs.recover_stale_research_jobs()
    detail = research_jobs.get_research_job(job["job_id"])
    audit = research_jobs.list_research_job_recoveries(job["job_id"])
    assert result["recovered_for_retry"] == 1
    assert detail["recovery_count"] == 1
    assert detail["worker_id"] is None
    assert audit["total"] == 1
    assert audit["items"][0]["previous_worker_id"] == "worker-old"
    assert audit["items"][0]["outcome"] == "retry_wait"
    assert detail["available_at"] > detail["updated_at"]


def test_recovery_does_not_touch_unexpired_or_missing_leases(isolated_db):
    live = research_jobs.create_research_job("EURUSD")
    research_jobs.claim_research_job(live["job_id"])
    with database.get_connection() as connection:
        connection.execute("UPDATE research_jobs SET lease_expires_at = NULL WHERE job_id = ?", (live["job_id"],))
    result = research_jobs.recover_stale_research_jobs()
    assert result["recovered_for_retry"] == 0
    assert research_jobs.get_research_job(live["job_id"])["status"] == "running"


def test_worker_capacity_is_enforced_atomically(isolated_db):
    first = research_jobs.create_research_job("EURUSD")
    second = research_jobs.create_research_job("XAUUSD")
    claim = research_jobs.claim_research_job(first["job_id"], worker_id="pool-a", max_active_jobs=1)
    assert claim is not None
    assert research_jobs.claim_research_job(second["job_id"], worker_id="pool-a", max_active_jobs=1) is None
    assert research_jobs.claim_research_job(second["job_id"], worker_id="pool-a", max_active_jobs=2) is not None


def test_recovery_attempt_limit_becomes_terminal(isolated_db):
    job = research_jobs.create_research_job("EURUSD", max_attempts=1)
    research_jobs.claim_research_job(job["job_id"], worker_id="worker-expired")
    with database.get_connection() as connection:
        connection.execute("UPDATE research_jobs SET lease_expires_at = '2000-01-01T00:00:00+00:00' WHERE job_id = ?", (job["job_id"],))
    result = research_jobs.recover_stale_research_jobs()
    detail = research_jobs.get_research_job(job["job_id"])
    assert result["terminal"] == 1
    assert detail["status"] == "failed"
    assert detail["recovery_count"] == 1



def test_concurrent_workers_claim_distinct_jobs(isolated_db):
    from concurrent.futures import ThreadPoolExecutor

    jobs = [research_jobs.create_research_job("EURUSD") for _ in range(8)]

    def claim(index):
        return research_jobs.claim_research_job(worker_id=f"worker-{index}")

    with ThreadPoolExecutor(max_workers=8) as pool:
        claims = list(pool.map(claim, range(8)))

    claimed_ids = [item["job_id"] for item in claims if item is not None]
    assert len(claimed_ids) == 8
    assert len(set(claimed_ids)) == 8
    assert set(claimed_ids) == {job["job_id"] for job in jobs}


def test_simultaneous_recovery_is_idempotent(isolated_db):
    from concurrent.futures import ThreadPoolExecutor

    job = research_jobs.create_research_job("EURUSD", max_attempts=3)
    research_jobs.claim_research_job(job["job_id"], worker_id="worker-crashed")
    with database.get_connection() as connection:
        connection.execute(
            "UPDATE research_jobs SET lease_expires_at = '2000-01-01T00:00:00+00:00' WHERE job_id = ?",
            (job["job_id"],),
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: research_jobs.recover_stale_research_jobs(), range(2)))

    assert sum(result["recovered_for_retry"] for result in results) == 1
    assert research_jobs.list_research_job_recoveries(job["job_id"])["total"] == 1



def test_cancel_request_is_visible_only_to_current_live_lease(isolated_db):
    job = research_jobs.create_research_job("EURUSD")
    claim = research_jobs.claim_research_job(job["job_id"], worker_id="worker-a")
    assert research_jobs.is_research_job_cancel_requested(job["job_id"], claim["lease_token"], "worker-a") is False
    research_jobs.cancel_research_job(job["job_id"])
    assert research_jobs.is_research_job_cancel_requested(job["job_id"], claim["lease_token"], "worker-a") is True
    with pytest.raises(ValueError, match="lease"):
        research_jobs.is_research_job_cancel_requested(job["job_id"], claim["lease_token"], "worker-b")


def test_retry_attempt_inherits_last_durable_checkpoint(isolated_db):
    job = research_jobs.create_research_job("EURUSD", max_attempts=2)
    first = research_jobs.claim_research_job(job["job_id"], worker_id="worker-a")
    research_jobs.save_research_job_checkpoint(job["job_id"], first["lease_token"],
        {"phase": "market_analysis", "completed_phases": ["market_data"]}, worker_id="worker-a")
    research_jobs.fail_research_job(job["job_id"], first["lease_token"], "temporary provider timeout", worker_id="worker-a")
    with database.get_connection() as connection:
        connection.execute("UPDATE research_jobs SET available_at = '2000-01-01T00:00:00+00:00' WHERE job_id = ?", (job["job_id"],))
    second = research_jobs.claim_research_job(job["job_id"], worker_id="worker-b")
    detail = research_jobs.get_research_job(job["job_id"])
    assert second["checkpoint"]["phase"] == "market_analysis"
    assert detail["attempt_history"][1]["checkpoint"]["phase"] == "market_analysis"


def test_checkpoint_is_versioned_signed_and_monotonic(isolated_db):
    job = research_jobs.create_research_job("EURUSD", "H1", 300)
    claim = research_jobs.claim_research_job(job["job_id"], worker_id="worker-a")
    first = research_jobs.save_research_job_checkpoint(
        job["job_id"], claim["lease_token"],
        {"phase": "market_data", "completed_phases": ["market_data"], "completed": True},
        worker_id="worker-a",
    )
    second = research_jobs.save_research_job_checkpoint(
        job["job_id"], claim["lease_token"],
        {"phase": "data_quality", "completed_phases": ["market_data"]},
        worker_id="worker-a",
    )
    detail = research_jobs.get_research_job(job["job_id"])
    assert first["checkpoint_version"] == 1
    assert second["checkpoint_sequence"] == 2
    assert detail["checkpoint_status"] == "verified"
    assert detail["checkpoint"]["sequence"] == 2
    assert detail["checkpoint"]["phase"] == "data_quality"


def test_corrupt_checkpoint_is_rejected_and_audited_on_retry(isolated_db):
    job = research_jobs.create_research_job("EURUSD", max_attempts=2)
    claim = research_jobs.claim_research_job(job["job_id"], worker_id="worker-a")
    research_jobs.save_research_job_checkpoint(
        job["job_id"], claim["lease_token"],
        {"phase": "market_data", "completed_phases": []},
        worker_id="worker-a",
    )
    with database.get_connection() as connection:
        connection.execute(
            "UPDATE research_jobs SET checkpoint_json = ? WHERE job_id = ?",
            ('{"schema_version":1,"phase":"market_data","checksum":"tampered"}', job["job_id"]),
        )
    research_jobs.fail_research_job(
        job["job_id"], claim["lease_token"], "temporary provider timeout",
        worker_id="worker-a",
    )
    with database.get_connection() as connection:
        connection.execute(
            "UPDATE research_jobs SET available_at = '2000-01-01T00:00:00+00:00' WHERE job_id = ?",
            (job["job_id"],),
        )
    retry = research_jobs.claim_research_job(job["job_id"], worker_id="worker-b")
    assert retry["checkpoint"] == {}
    assert retry["checkpoint_status"] == "empty"
    events = research_jobs.list_research_job_checkpoint_events(job["job_id"])
    assert events["items"][0]["event_type"] == "checkpoint_rejected"
    assert events["items"][0]["reason"] == "integrity_mismatch"


def test_checkpoint_is_bound_to_job_parameters(isolated_db):
    job = research_jobs.create_research_job("EURUSD", "H1", 300, max_attempts=2)
    claim = research_jobs.claim_research_job(job["job_id"])
    research_jobs.save_research_job_checkpoint(
        job["job_id"], claim["lease_token"],
        {"phase": "market_data", "completed_phases": []},
    )
    with database.get_connection() as connection:
        connection.execute("UPDATE research_jobs SET candle_limit = 301 WHERE job_id = ?", (job["job_id"],))
    stored = research_jobs.get_research_job(job["job_id"])
    assert stored["checkpoint_status"] == "job_parameters_mismatch"
    assert stored["checkpoint"] == {}


def test_checkpoint_rejects_non_monotonic_completed_phases(isolated_db):
    job = research_jobs.create_research_job("EURUSD")
    claim = research_jobs.claim_research_job(job["job_id"])
    with pytest.raises(ValueError, match="unique and ordered"):
        research_jobs.save_research_job_checkpoint(
            job["job_id"], claim["lease_token"],
            {"phase": "market_analysis", "completed_phases": ["data_quality", "market_data"]},
        )


def test_running_cancellation_records_first_request_time(isolated_db):
    job = research_jobs.create_research_job("EURUSD")
    claim = research_jobs.claim_research_job(job["job_id"])
    first = research_jobs.cancel_research_job(job["job_id"])
    second = research_jobs.cancel_research_job(job["job_id"])
    detail = research_jobs.get_research_job(job["job_id"])
    assert first["cancel_requested"] is True
    assert second["cancel_requested"] is True
    assert detail["cancel_requested_at"]


def test_malformed_checkpoint_json_is_quarantined_without_blocking_retry(isolated_db):
    job = research_jobs.create_research_job("EURUSD", max_attempts=2)
    claim = research_jobs.claim_research_job(job["job_id"])
    with database.get_connection() as connection:
        connection.execute(
            "UPDATE research_jobs SET checkpoint_json = ? WHERE job_id = ?",
            ("{not-valid-json", job["job_id"]),
        )
    research_jobs.fail_research_job(job["job_id"], claim["lease_token"], "temporary provider timeout")
    with database.get_connection() as connection:
        connection.execute(
            "UPDATE research_jobs SET available_at = '2000-01-01T00:00:00+00:00' WHERE job_id = ?",
            (job["job_id"],),
        )
    retry = research_jobs.claim_research_job(job["job_id"])
    assert retry["status"] == "running"
    assert retry["checkpoint"] == {}
    assert research_jobs.list_research_job_checkpoint_events(job["job_id"])["items"][0]["reason"] == "unsupported_or_legacy_schema"


def test_legacy_unversioned_checkpoint_is_not_resumed(isolated_db):
    job = research_jobs.create_research_job("EURUSD", max_attempts=2)
    claim = research_jobs.claim_research_job(job["job_id"])
    with database.get_connection() as connection:
        connection.execute(
            "UPDATE research_jobs SET checkpoint_json = ? WHERE job_id = ?",
            ('{"phase":"market_analysis","completed_phases":["market_data"]}', job["job_id"]),
        )
    research_jobs.fail_research_job(job["job_id"], claim["lease_token"], "temporary provider timeout")
    with database.get_connection() as connection:
        connection.execute(
            "UPDATE research_jobs SET available_at = '2000-01-01T00:00:00+00:00' WHERE job_id = ?",
            (job["job_id"],),
        )
    retry = research_jobs.claim_research_job(job["job_id"])
    assert retry["checkpoint"] == {}
    assert research_jobs.list_research_job_checkpoint_events(job["job_id"])["items"][0]["reason"] == "unsupported_or_legacy_schema"


def test_checkpoint_payload_size_is_bounded(isolated_db):
    job = research_jobs.create_research_job("EURUSD")
    claim = research_jobs.claim_research_job(job["job_id"])
    with pytest.raises(ValueError, match="64 KB"):
        research_jobs.save_research_job_checkpoint(
            job["job_id"], claim["lease_token"],
            {"phase": "market_data", "large": "x" * 70000},
        )


def test_cancel_and_completion_race_has_one_consistent_terminal_state(isolated_db):
    import threading
    job = research_jobs.create_research_job("EURUSD")
    claim = research_jobs.claim_research_job(job["job_id"])
    barrier = threading.Barrier(2)
    outcomes = {}

    def request_cancel():
        barrier.wait()
        outcomes["cancel"] = research_jobs.cancel_research_job(job["job_id"])

    def complete():
        barrier.wait()
        outcomes["complete"] = research_jobs.complete_research_job(
            job["job_id"], claim["lease_token"], {"status": "completed"}
        )

    threads = [threading.Thread(target=request_cancel), threading.Thread(target=complete)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(3)
    detail = research_jobs.get_research_job(job["job_id"])
    assert detail["status"] in {"completed", "cancelled"}
    if outcomes["cancel"]["cancel_requested"]:
        assert detail["status"] == "cancelled"
    else:
        assert detail["status"] == "completed"


def test_checkpoint_event_limit_is_validated(isolated_db):
    with pytest.raises(ValueError, match="limit"):
        research_jobs.list_research_job_checkpoint_events("job-1", limit=0)


def test_attempt_history_keeps_verified_checkpoint_snapshot(isolated_db):
    job = research_jobs.create_research_job("EURUSD", max_attempts=2)
    first = research_jobs.claim_research_job(job["job_id"], worker_id="worker-a")
    research_jobs.save_research_job_checkpoint(
        job["job_id"], first["lease_token"],
        {"phase": "market_data", "completed_phases": ["market_data"]},
        worker_id="worker-a",
    )
    research_jobs.fail_research_job(
        job["job_id"], first["lease_token"], "temporary provider timeout",
        worker_id="worker-a",
    )
    detail = research_jobs.get_research_job(job["job_id"])
    assert detail["attempt_history"][0]["checkpoint_status"] == "verified"
    assert detail["attempt_history"][0]["checkpoint"]["phase"] == "market_data"


def test_checkpoint_phase_cannot_regress_within_same_attempt(isolated_db):
    job = research_jobs.create_research_job("EURUSD")
    claim = research_jobs.claim_research_job(job["job_id"])
    research_jobs.save_research_job_checkpoint(
        job["job_id"], claim["lease_token"],
        {"phase": "market_analysis", "completed_phases": ["market_data", "data_quality"]},
    )
    with pytest.raises(ValueError, match="cannot move backwards"):
        research_jobs.save_research_job_checkpoint(
            job["job_id"], claim["lease_token"],
            {"phase": "data_quality", "completed_phases": ["market_data"]},
        )


def test_checkpoint_phase_can_replay_on_new_attempt(isolated_db):
    job = research_jobs.create_research_job("EURUSD", max_attempts=2)
    first = research_jobs.claim_research_job(job["job_id"])
    research_jobs.save_research_job_checkpoint(
        job["job_id"], first["lease_token"],
        {"phase": "market_analysis", "completed_phases": ["market_data", "data_quality"]},
    )
    research_jobs.fail_research_job(job["job_id"], first["lease_token"], "temporary provider timeout")
    with database.get_connection() as connection:
        connection.execute("UPDATE research_jobs SET available_at = '2000-01-01T00:00:00+00:00' WHERE job_id = ?",
                           (job["job_id"],))
    second = research_jobs.claim_research_job(job["job_id"])
    replay = research_jobs.save_research_job_checkpoint(
        job["job_id"], second["lease_token"],
        {"phase": "market_data", "completed_phases": []},
    )
    detail = research_jobs.get_research_job(job["job_id"])
    assert replay["checkpoint_sequence"] == 2
    assert detail["checkpoint"]["attempt_number"] == 2
    assert detail["checkpoint_recovery"]["policy"] == "replay_from_start"


def test_recovery_status_explains_replay_only_policy(isolated_db):
    job = research_jobs.create_research_job("EURUSD")
    recovery = research_jobs.get_research_job_recovery_status(job["job_id"])
    assert recovery["recovery_policy"] == "replay_from_start"
    assert recovery["resumable"] is False
    assert recovery["recovery_reason"] == "empty"
    assert recovery["broker_orders_enabled"] is False


def test_checkpoint_saves_are_audited_and_counted(isolated_db):
    job = research_jobs.create_research_job("EURUSD")
    claim = research_jobs.claim_research_job(job["job_id"])
    research_jobs.save_research_job_checkpoint(
        job["job_id"], claim["lease_token"],
        {"phase": "market_data", "completed_phases": []},
    )
    events = research_jobs.list_research_job_checkpoint_events(job["job_id"])
    assert events["items"][0]["event_type"] == "checkpoint_saved"
    assert research_jobs.get_research_job_metrics()["checkpoint_events"]["checkpoint_saved"] == 1


def test_retry_records_replay_required_event(isolated_db):
    job = research_jobs.create_research_job("EURUSD", max_attempts=2)
    first = research_jobs.claim_research_job(job["job_id"])
    research_jobs.save_research_job_checkpoint(
        job["job_id"], first["lease_token"],
        {"phase": "market_analysis", "completed_phases": ["market_data", "data_quality"]},
    )
    research_jobs.fail_research_job(job["job_id"], first["lease_token"], "temporary provider timeout")
    with database.get_connection() as connection:
        connection.execute("UPDATE research_jobs SET available_at = '2000-01-01T00:00:00+00:00' WHERE job_id = ?",
                           (job["job_id"],))
    retry = research_jobs.claim_research_job(job["job_id"])
    assert retry["attempts"] == 2
    events = research_jobs.list_research_job_checkpoint_events(job["job_id"])
    assert any(event["event_type"] == "checkpoint_replay_required" for event in events["items"])


def test_cancel_request_is_audited_once(isolated_db):
    job = research_jobs.create_research_job("EURUSD")
    research_jobs.claim_research_job(job["job_id"])
    research_jobs.cancel_research_job(job["job_id"])
    research_jobs.cancel_research_job(job["job_id"])
    events = research_jobs.list_research_job_checkpoint_events(job["job_id"])
    assert sum(event["event_type"] == "cancel_requested" for event in events["items"]) == 1


def test_queued_cancellation_does_not_create_worker_cancel_request(isolated_db):
    job = research_jobs.create_research_job("EURUSD")
    result = research_jobs.cancel_research_job(job["job_id"])
    assert result["status"] == "cancelled"
    assert result["cancel_requested"] is False
    assert research_jobs.list_research_job_checkpoint_events(job["job_id"])["total"] == 0

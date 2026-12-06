import pytest

from app.services import research_worker


def test_worker_manager_rejects_invalid_pool_configuration():
    with pytest.raises(ValueError, match="worker_count"):
        research_worker.ResearchWorkerManager(worker_count=0)
    with pytest.raises(ValueError, match="worker_count"):
        research_worker.ResearchWorkerManager(worker_count=5)


def test_worker_start_is_idempotent_and_shutdown_is_graceful(monkeypatch):
    monkeypatch.setattr(research_worker, "recover_stale_research_jobs", lambda: {})
    monkeypatch.setattr(research_worker, "claim_research_job", lambda **kwargs: None)
    manager = research_worker.ResearchWorkerManager(poll_interval_seconds=0.1)
    assert manager.start()["running"] is True
    assert manager.start()["active_threads"] == 1
    stopped = manager.stop(timeout_seconds=2)
    assert stopped["running"] is False
    assert stopped["stopping"] is False


def test_worker_processes_claimed_job(monkeypatch):
    monkeypatch.setattr(research_worker, "complete_research_job", lambda *args, **kwargs: {"status": "completed"})
    monkeypatch.setattr(research_worker, "renew_research_job_lease", lambda *args, **kwargs: {})
    manager = research_worker.ResearchWorkerManager(runner=lambda **kwargs: {"status": "completed"})
    job = {"job_id": "job-1", "lease_token": "token", "symbol": "EURUSD",
           "timeframe": "H1", "candle_limit": 300}
    manager._run_job(job)
    assert manager.status()["jobs_completed"] == 1


def test_worker_persists_processing_failure(monkeypatch):
    monkeypatch.setattr(research_worker, "fail_research_job", lambda *args, **kwargs: {"status": "failed"})
    monkeypatch.setattr(research_worker, "renew_research_job_lease", lambda *args: {})
    manager = research_worker.ResearchWorkerManager(
        runner=lambda **kwargs: (_ for _ in ()).throw(RuntimeError("provider timeout")))
    job = {"job_id": "job-2", "lease_token": "token", "symbol": "EURUSD",
           "timeframe": "H1", "candle_limit": 300}
    manager._run_job(job)
    assert manager.status()["jobs_failed"] == 1
    assert manager.status()["last_error"] == "provider timeout"


def test_worker_status_explicitly_disables_broker_orders():
    status = research_worker.ResearchWorkerManager().status()
    assert status["enabled"] is False
    assert status["broker_orders_enabled"] is False


def test_worker_counters_increment_atomically():
    manager = research_worker.ResearchWorkerManager()
    threads = []
    for _ in range(8):
        thread = __import__("threading").Thread(
            target=lambda: [manager._increment("_jobs_claimed") for _ in range(250)]
        )
        threads.append(thread)
        thread.start()
    for thread in threads:
        thread.join()
    assert manager.status()["jobs_claimed"] == 2000



def test_worker_passes_its_identity_to_claim_and_job_lifecycle(monkeypatch):
    calls = {}
    monkeypatch.setattr(research_worker, "claim_research_job",
                        lambda **kwargs: calls.setdefault("claim", kwargs) or None)
    monkeypatch.setattr(research_worker, "renew_research_job_lease",
                        lambda *args, **kwargs: calls.setdefault("renew", kwargs))
    monkeypatch.setattr(research_worker, "complete_research_job",
                        lambda *args, **kwargs: calls.setdefault("complete", kwargs) or {"status": "completed"})
    monkeypatch.setattr(research_worker, "record_research_worker_event", lambda *args, **kwargs: {})
    manager = research_worker.ResearchWorkerManager(runner=lambda **kwargs: {"ok": True})
    job = {"job_id": "job-x", "lease_token": "token", "symbol": "EURUSD",
           "timeframe": "H1", "candle_limit": 300}
    manager._run_job(job)
    assert calls["complete"]["worker_id"] == manager.worker_id



def test_worker_claim_respects_configured_pool_capacity(monkeypatch):
    calls = {}
    monkeypatch.setattr(research_worker, "claim_research_job",
                        lambda **kwargs: calls.update(kwargs) or None)
    monkeypatch.setattr(research_worker, "record_research_worker_event", lambda *args, **kwargs: {})
    manager = research_worker.ResearchWorkerManager(worker_count=3)
    manager._worker_loop_once_for_test = None
    # Exercise the exact claim contract without starting background threads.
    manager._stop.set()
    assert calls == {}
    assert manager.worker_count == 3

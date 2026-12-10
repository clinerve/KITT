import pytest

from app.services import research_worker


@pytest.fixture(autouse=True)
def default_research_job_callbacks(monkeypatch):
    monkeypatch.setattr(research_worker, "is_research_job_cancel_requested", lambda *args, **kwargs: False)
    monkeypatch.setattr(research_worker, "save_research_job_checkpoint", lambda *args, **kwargs: {"checkpoint_saved": True})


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
    manager = research_worker.ResearchWorkerManager(worker_count=3)
    assert manager._claim_job() is None
    assert calls["worker_id"] == manager.worker_id
    assert calls["max_active_jobs"] == 3



def test_lease_loss_prevents_stale_completion(monkeypatch):
    import time
    calls = {"completed": 0, "events": []}
    monkeypatch.setattr(research_worker, "renew_research_job_lease",
                        lambda *args, **kwargs: (_ for _ in ()).throw(ValueError("lease expired")))
    monkeypatch.setattr(research_worker, "complete_research_job",
                        lambda *args, **kwargs: calls.update(completed=calls["completed"] + 1))
    monkeypatch.setattr(research_worker, "record_research_worker_event",
                        lambda worker_id, event_type, details=None, severity="info":
                        calls["events"].append((event_type, severity)))
    manager = research_worker.ResearchWorkerManager(
        heartbeat_interval_seconds=5,
        runner=lambda **kwargs: (time.sleep(0.05) or {"ok": True}),
    )
    manager.heartbeat_interval_seconds = 0.01
    job = {"job_id": "lease-lost-job", "lease_token": "token", "symbol": "EURUSD",
           "timeframe": "H1", "candle_limit": 300}
    manager._run_job(job)
    assert calls["completed"] == 0
    assert manager.status()["jobs_lease_lost"] == 1
    assert ("job_lease_lost", "error") in calls["events"]


def test_registry_heartbeat_failure_stops_new_claims(monkeypatch):
    monkeypatch.setattr(research_worker, "heartbeat_research_worker",
                        lambda worker_id: (_ for _ in ()).throw(RuntimeError("registry unavailable")))
    monkeypatch.setattr(research_worker, "record_research_worker_event", lambda *args, **kwargs: {})
    manager = research_worker.ResearchWorkerManager(heartbeat_interval_seconds=5)
    manager._registry_healthy.set()
    manager._registry_heartbeat_loop()
    assert manager._stop.is_set()
    assert not manager.status()["registry_healthy"]


def test_shutdown_timeout_is_visible():
    manager = research_worker.ResearchWorkerManager()
    blocker = __import__("threading").Event()
    thread = __import__("threading").Thread(target=blocker.wait, daemon=True)
    thread.start()
    manager._threads = [thread]
    manager._event = lambda *args, **kwargs: None
    status = manager.stop(timeout_seconds=0)
    assert status["shutdown_timed_out"] is True
    blocker.set()
    thread.join(timeout=1)



def test_completion_rejected_for_expired_lease_is_counted_as_lease_loss(monkeypatch):
    calls = {"failed": 0, "events": []}
    monkeypatch.setattr(research_worker, "complete_research_job",
                        lambda *args, **kwargs: (_ for _ in ()).throw(ValueError("Research job lease is no longer valid.")))
    monkeypatch.setattr(research_worker, "fail_research_job",
                        lambda *args, **kwargs: calls.update(failed=calls["failed"] + 1))
    monkeypatch.setattr(research_worker, "record_research_worker_event",
                        lambda worker_id, event_type, details=None, severity="info":
                        calls["events"].append(event_type))
    manager = research_worker.ResearchWorkerManager(runner=lambda **kwargs: {"ok": True})
    manager._run_job({"job_id": "late-expiry", "lease_token": "token", "symbol": "EURUSD",
                      "timeframe": "H1", "candle_limit": 300})
    assert manager.status()["jobs_lease_lost"] == 1
    assert calls["failed"] == 0
    assert "job_lease_lost" in calls["events"]


def test_worker_start_aborts_when_registry_registration_fails(monkeypatch):
    monkeypatch.setattr(research_worker, "register_research_worker",
                        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("registry unavailable")))
    manager = research_worker.ResearchWorkerManager()
    status = manager.start()
    assert status["active_threads"] == 0
    assert status["registry_healthy"] is False
    assert manager.stop(timeout_seconds=1)["running"] is False



def test_worker_passes_cooperative_cancel_and_checkpoint_callbacks(monkeypatch):
    captured = {}
    monkeypatch.setattr(research_worker, "is_research_job_cancel_requested", lambda *args, **kwargs: False)
    monkeypatch.setattr(research_worker, "save_research_job_checkpoint",
                        lambda *args, **kwargs: captured.update(checkpoint=args[2]) or {"checkpoint_saved": True})
    monkeypatch.setattr(research_worker, "complete_research_job", lambda *args, **kwargs: {"status": "completed"})
    monkeypatch.setattr(research_worker, "record_research_worker_event", lambda *args, **kwargs: {})
    def runner(**kwargs):
        assert kwargs["cancel_check"]() is False
        kwargs["progress_callback"]({"phase": "market_data", "completed": True})
        return {"ok": True}
    manager = research_worker.ResearchWorkerManager(runner=runner)
    manager._run_job({"job_id": "checkpoint-job", "lease_token": "token", "symbol": "EURUSD", "timeframe": "H1", "candle_limit": 300})
    assert captured["checkpoint"]["phase"] == "market_data"


def test_worker_acknowledges_cooperative_cancellation(monkeypatch):
    events = []
    monkeypatch.setattr(research_worker, "is_research_job_cancel_requested", lambda *args, **kwargs: True)
    monkeypatch.setattr(research_worker, "complete_research_job", lambda *args, **kwargs: {"status": "cancelled"})
    monkeypatch.setattr(research_worker, "record_research_worker_event",
                        lambda worker_id, event_type, details=None, severity="info": events.append(event_type))
    manager = research_worker.ResearchWorkerManager(
        runner=lambda **kwargs: (_ for _ in ()).throw(research_worker.ResearchJobCancelled("cancelled at phase boundary"))
    )
    manager._run_job({"job_id": "cancel-job", "lease_token": "token", "symbol": "EURUSD", "timeframe": "H1", "candle_limit": 300})
    assert "job_cancelled" in events


def test_worker_tracks_active_job_and_shutdown_metadata(monkeypatch):
    import threading
    import time
    entered = threading.Event()
    release = threading.Event()
    monkeypatch.setattr(research_worker, "complete_research_job", lambda *args, **kwargs: {"status": "completed"})
    manager = research_worker.ResearchWorkerManager(
        runner=lambda **kwargs: (entered.set(), release.wait(2), {"ok": True})[-1]
    )
    job = {"job_id": "visible-active-job", "lease_token": "token", "symbol": "EURUSD",
           "timeframe": "H1", "candle_limit": 300}
    thread = threading.Thread(target=manager._run_job, args=(job,))
    thread.start()
    assert entered.wait(1)
    status = manager.status()
    assert status["active_job_count"] == 1
    assert status["active_job_ids"] == ["visible-active-job"]
    release.set()
    thread.join(2)
    assert manager.status()["active_job_count"] == 0


def test_shutdown_status_resets_when_worker_manager_restarts(monkeypatch):
    monkeypatch.setattr(research_worker, "register_research_worker", lambda *args, **kwargs: {})
    monkeypatch.setattr(research_worker, "mark_research_worker_offline", lambda *args, **kwargs: {})
    monkeypatch.setattr(research_worker, "recover_stale_research_jobs", lambda: {})
    monkeypatch.setattr(research_worker, "claim_research_job", lambda **kwargs: None)
    manager = research_worker.ResearchWorkerManager(poll_interval_seconds=0.1)
    manager.start()
    manager.stop(timeout_seconds=1)
    assert manager.status()["shutdown_completed_at"] is not None
    manager.start()
    assert manager.status()["shutdown_started_at"] is None
    manager.stop(timeout_seconds=1)


def test_worker_starts_artifact_validation_for_verified_prior_checkpoint(monkeypatch):
    events = []
    monkeypatch.setattr(research_worker, "complete_research_job", lambda *args, **kwargs: {"status": "completed"})
    monkeypatch.setattr(research_worker, "record_research_worker_event",
                        lambda worker_id, event_type, details=None, severity="info": events.append((event_type, details, severity)))
    manager = research_worker.ResearchWorkerManager(runner=lambda **kwargs: {"ok": True})
    manager._run_job({
        "job_id": "replay-job", "lease_token": "token", "symbol": "EURUSD",
        "timeframe": "H1", "candle_limit": 300, "checkpoint_status": "verified",
        "checkpoint_sequence": 4, "checkpoint": {"phase": "market_analysis"},
    })
    replay = next(event for event in events if event[0] == "job_recovery_artifact_validation_started")
    assert replay[1]["checkpoint_sequence"] == 4
    assert replay[2] == "info"



def test_worker_supplies_lease_bound_phase_artifact_callback(monkeypatch):
    captured = {}
    monkeypatch.setattr(research_worker, "complete_research_job",
                        lambda *args, **kwargs: {"status": "completed"})
    monkeypatch.setattr(research_worker, "save_research_phase_artifact",
                        lambda *args, **kwargs: captured.update(args=args, kwargs=kwargs)
                        or {"payload_hash": "b" * 64})
    def runner(**kwargs):
        result = kwargs["artifact_callback"](
            "market_data", {"candles": []}, {},
        )
        assert result["payload_hash"] == "b" * 64
        return {"status": "completed"}
    manager = research_worker.ResearchWorkerManager(runner=runner)
    manager._run_job({
        "job_id": "artifact-worker-job", "lease_token": "lease-token",
        "symbol": "EURUSD", "timeframe": "H1", "candle_limit": 300,
    })
    assert captured["args"][:3] == (
        "artifact-worker-job", "lease-token", "market_data",
    )
    assert captured["kwargs"]["worker_id"] == manager.worker_id



def test_worker_supplies_lease_bound_artifact_loader(monkeypatch):
    captured = {}
    monkeypatch.setattr(research_worker, "complete_research_job",
                        lambda *args, **kwargs: {"status": "completed"})
    monkeypatch.setattr(
        research_worker, "load_reusable_research_phase_artifact",
        lambda *args, **kwargs: captured.update(args=args, kwargs=kwargs)
        or {"payload_hash": "c" * 64, "payload": {}},
    )
    def runner(**kwargs):
        loaded = kwargs["artifact_loader"]("market_data", {})
        assert loaded["payload_hash"] == "c" * 64
        return {"status": "completed"}
    manager = research_worker.ResearchWorkerManager(runner=runner)
    manager._run_job({
        "job_id": "artifact-loader-job", "lease_token": "loader-token",
        "symbol": "EURUSD", "timeframe": "H1", "candle_limit": 300,
        "attempts": 2,
    })
    assert captured["args"][:4] == (
        "artifact-loader-job", "loader-token", "market_data", 2,
    )
    assert captured["kwargs"]["worker_id"] == manager.worker_id



def test_lease_loss_triggers_cooperative_cancel_without_stale_completion(monkeypatch):
    import time
    calls = {"completed": 0}
    monkeypatch.setattr(
        research_worker, "renew_research_job_lease",
        lambda *args, **kwargs: (_ for _ in ()).throw(ValueError("lease expired")),
    )
    monkeypatch.setattr(
        research_worker, "complete_research_job",
        lambda *args, **kwargs: calls.update(completed=calls["completed"] + 1),
    )
    manager = research_worker.ResearchWorkerManager(heartbeat_interval_seconds=5)
    manager.heartbeat_interval_seconds = 0.01

    def runner(**kwargs):
        deadline = time.monotonic() + 1
        while not kwargs["cancel_check"]() and time.monotonic() < deadline:
            time.sleep(0.005)
        assert kwargs["cancel_check"]() is True
        raise research_worker.ResearchJobCancelled("lease loss requested cancellation")

    manager._runner = runner
    manager._run_job({
        "job_id": "lease-cancel-job", "lease_token": "token",
        "symbol": "EURUSD", "timeframe": "H1", "candle_limit": 300,
    })
    assert calls["completed"] == 0
    assert manager.status()["jobs_lease_lost"] == 1


def test_progress_callback_refuses_checkpoint_after_lease_loss(monkeypatch):
    import time
    calls = {"checkpoints": 0, "completed": 0}
    monkeypatch.setattr(
        research_worker, "renew_research_job_lease",
        lambda *args, **kwargs: (_ for _ in ()).throw(ValueError("lease expired")),
    )
    monkeypatch.setattr(
        research_worker, "save_research_job_checkpoint",
        lambda *args, **kwargs: calls.update(checkpoints=calls["checkpoints"] + 1),
    )
    monkeypatch.setattr(
        research_worker, "complete_research_job",
        lambda *args, **kwargs: calls.update(completed=calls["completed"] + 1),
    )
    manager = research_worker.ResearchWorkerManager(heartbeat_interval_seconds=5)
    manager.heartbeat_interval_seconds = 0.01

    def runner(**kwargs):
        deadline = time.monotonic() + 1
        while not kwargs["cancel_check"]() and time.monotonic() < deadline:
            time.sleep(0.005)
        kwargs["progress_callback"]({"phase": "market_data"})

    manager._runner = runner
    manager._run_job({
        "job_id": "lease-checkpoint-job", "lease_token": "token",
        "symbol": "EURUSD", "timeframe": "H1", "candle_limit": 300,
    })
    assert calls["checkpoints"] == 0
    assert calls["completed"] == 0
    assert manager.status()["jobs_lease_lost"] == 1

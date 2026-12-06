from __future__ import annotations

import logging
import os
import socket
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Callable

from app.services.research_workers import (
    heartbeat_research_worker, mark_research_worker_offline,
    register_research_worker, record_research_worker_event,
)
from app.services.research_jobs import (
    claim_research_job, complete_research_job, fail_research_job,
    recover_stale_research_jobs, renew_research_job_lease,
    save_research_job_checkpoint, is_research_job_cancel_requested,
    ResearchJobCancelled,
)
from app.services.research_phase_artifacts import (
    load_reusable_research_phase_artifact, save_research_phase_artifact,
)

logger = logging.getLogger(__name__)


class ResearchWorkerManager:
    """Bounded in-process worker pool; processes research jobs only."""

    def __init__(self, worker_count: int = 1, poll_interval_seconds: float = 2.0,
                 lease_seconds: int = 900, heartbeat_interval_seconds: float = 60.0,
                 runner: Callable[..., dict] | None = None) -> None:
        self._validate_config(worker_count, poll_interval_seconds, lease_seconds, heartbeat_interval_seconds)
        self.worker_count = worker_count
        self.poll_interval_seconds = float(poll_interval_seconds)
        self.lease_seconds = lease_seconds
        self.heartbeat_interval_seconds = float(heartbeat_interval_seconds)
        self._runner = runner
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._started_at = self._last_error = self._last_job_at = None
        self._jobs_completed = self._jobs_failed = self._jobs_claimed = 0
        self._jobs_lease_lost = 0
        self._shutdown_timed_out = False
        self._shutdown_started_at = None
        self._shutdown_completed_at = None
        self._active_jobs: dict[str, str] = {}
        self._registry_healthy = threading.Event()
        self.worker_id = str(uuid.uuid4())
        self._registry_heartbeat_thread: threading.Thread | None = None

    @staticmethod
    def _validate_config(worker_count, poll_interval_seconds, lease_seconds, heartbeat_interval_seconds):
        if isinstance(worker_count, bool) or not isinstance(worker_count, int) or not 1 <= worker_count <= 4:
            raise ValueError("worker_count must be between 1 and 4.")
        if not 0.1 <= float(poll_interval_seconds) <= 60:
            raise ValueError("poll_interval_seconds must be between 0.1 and 60.")
        if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int) or not 30 <= lease_seconds <= 3600:
            raise ValueError("lease_seconds must be between 30 and 3600.")
        if not 5 <= float(heartbeat_interval_seconds) < lease_seconds:
            raise ValueError("heartbeat interval must be at least 5 and below the lease.")

    def start(self) -> dict:
        with self._lock:
            self._validate_config(self.worker_count, self.poll_interval_seconds,
                                  self.lease_seconds, self.heartbeat_interval_seconds)
            if any(thread.is_alive() for thread in self._threads):
                return self.status()
            self._stop.clear()
            self._registry_healthy.clear()
            self._shutdown_timed_out = False
            self._shutdown_started_at = None
            self._shutdown_completed_at = None
            self._threads = []
            self._started_at = datetime.now(timezone.utc).isoformat()
            try:
                register_research_worker(
                    self.worker_id, os.getpid(), socket.gethostname(),
                    {"worker_count": self.worker_count, "research_only": True},
                )
                self._registry_heartbeat_thread = threading.Thread(
                    target=self._registry_heartbeat_loop,
                    name=f"kitt-worker-registry-{self.worker_id[:8]}",
                    daemon=True,
                )
                self._registry_healthy.set()
                self._registry_heartbeat_thread.start()
            except Exception as exc:
                self._registry_healthy.clear()
                self._stop.set()
                self._last_error = str(exc)[:300]
                logger.exception("Research worker registration failed")
            try:
                recover_stale_research_jobs()
            except Exception as exc:
                self._last_error = str(exc)[:300]
                logger.exception("Stale research-job recovery failed")
            if not self._registry_healthy.is_set():
                self._event("worker_start_aborted", {"reason": "registry registration unavailable"}, "error")
                return self.status()
            for index in range(self.worker_count):
                thread = threading.Thread(target=self._worker_loop,
                    name=f"kitt-research-worker-{index + 1}", daemon=True)
                self._threads.append(thread)
                thread.start()
        return self.status()

    def stop(self, timeout_seconds: float = 30.0) -> dict:
        if not 0 <= float(timeout_seconds) <= 300:
            raise ValueError("timeout_seconds must be between 0 and 300.")
        self._shutdown_started_at = datetime.now(timezone.utc).isoformat()
        self._stop.set()
        deadline = time.monotonic() + float(timeout_seconds)
        for thread in self._threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        alive = any(thread.is_alive() for thread in self._threads)
        self._shutdown_timed_out = alive
        if alive:
            self._event("shutdown_timeout", {"active_threads": sum(t.is_alive() for t in self._threads),
                                               "timeout_seconds": float(timeout_seconds)}, "warning")
        if not alive:
            self._shutdown_completed_at = datetime.now(timezone.utc).isoformat()
            self._registry_healthy.clear()
            if self._registry_heartbeat_thread is not None:
                self._registry_heartbeat_thread.join(timeout=1)
            try:
                mark_research_worker_offline(self.worker_id)
            except Exception as exc:
                self._record(_last_error=str(exc)[:300])
                logger.exception("Could not mark research worker offline")
        return self.status()

    def status(self) -> dict:
        with self._lock:
            alive = sum(thread.is_alive() for thread in self._threads)
            return {
                "enabled": bool(self._threads), "running": alive > 0,
                "stopping": self._stop.is_set() and alive > 0,
                "worker_count": self.worker_count, "active_threads": alive,
                "started_at": self._started_at, "last_job_at": self._last_job_at,
                "last_error": self._last_error, "jobs_claimed": self._jobs_claimed,
                "jobs_completed": self._jobs_completed, "jobs_failed": self._jobs_failed,
                "jobs_lease_lost": self._jobs_lease_lost,
                "shutdown_timed_out": self._shutdown_timed_out,
                "shutdown_started_at": self._shutdown_started_at,
                "shutdown_completed_at": self._shutdown_completed_at,
                "active_job_ids": sorted(self._active_jobs),
                "active_job_count": len(self._active_jobs),
                "registry_healthy": self._registry_healthy.is_set(),
                "worker_id": self.worker_id,
                "registry_heartbeat_alive": bool(
                    self._registry_heartbeat_thread and self._registry_heartbeat_thread.is_alive()
                ),
                "research_only": True, "broker_orders_enabled": False,
            }

    def _record(self, **values) -> None:
        with self._lock:
            for key, value in values.items():
                setattr(self, key, value)

    def _increment(self, key: str) -> None:
        with self._lock:
            setattr(self, key, getattr(self, key) + 1)

    def _event(self, event_type: str, details: dict, severity: str = "info") -> None:
        try:
            record_research_worker_event(self.worker_id, event_type, details, severity)
        except Exception as exc:
            logger.warning("Could not persist worker event %s: %s", event_type, exc)

    def _record_lease_lost(self, job_id: str, reason: str) -> None:
        self._increment("_jobs_lease_lost")
        self._record(_last_error=str(reason)[:300])
        self._event("job_lease_lost", {"job_id": job_id, "reason": str(reason)[:200]}, "error")

    def _run_job(self, job: dict) -> None:
        with self._lock:
            self._active_jobs[job["job_id"]] = self.worker_id
        heartbeat_stop = threading.Event()
        lease_lost = threading.Event()
        token = job["lease_token"]
        if job.get("checkpoint") and job.get("checkpoint_status") == "verified":
            self._event("job_recovery_artifact_validation_started", {
                "job_id": job["job_id"],
                "checkpoint_sequence": job.get("checkpoint_sequence"),
                "checkpoint_phase": job["checkpoint"].get("phase"),
                "reason": "checkpoint_metadata_is_verified_separately_from_phase_artifacts",
            }, "info")

        def heartbeat() -> None:
            while not heartbeat_stop.wait(self.heartbeat_interval_seconds):
                try:
                    renew_research_job_lease(job["job_id"], token, self.lease_seconds, worker_id=self.worker_id)
                except Exception as exc:
                    lease_lost.set()
                    self._record(_last_error=str(exc)[:300])
                    self._event("job_lease_renewal_failed", {"job_id": job["job_id"],
                                                              "reason": str(exc)[:200]}, "warning")
                    logger.warning("Research job lease lost: %s", exc)
                    return

        heartbeat_thread = threading.Thread(target=heartbeat,
            name=f"kitt-heartbeat-{job['job_id'][:8]}", daemon=True)
        heartbeat_thread.start()
        try:
            if self._runner is None:
                from app.services.orchestrator import run_research_cycle
                runner = run_research_cycle
            else:
                runner = self._runner
            def cancel_check() -> bool:
                if lease_lost.is_set():
                    return True
                return is_research_job_cancel_requested(job["job_id"], token, worker_id=self.worker_id)

            def progress_callback(checkpoint: dict) -> None:
                if lease_lost.is_set():
                    raise ResearchJobCancelled("Research job lease was lost.")
                save_research_job_checkpoint(job["job_id"], token, checkpoint, worker_id=self.worker_id)

            def artifact_callback(phase: str, payload: dict, dependency_hashes: dict) -> dict | None:
                if lease_lost.is_set():
                    return None
                try:
                    return save_research_phase_artifact(
                        job["job_id"], token, phase, payload,
                        dependency_hashes=dependency_hashes,
                        worker_id=self.worker_id,
                    )
                except Exception as exc:
                    self._event("phase_artifact_save_skipped", {
                        "job_id": job["job_id"], "phase": phase,
                        "reason": str(exc)[:200],
                    }, "warning")
                    return None

            def artifact_loader(phase: str, dependency_hashes: dict) -> dict | None:
                if lease_lost.is_set():
                    return None
                return load_reusable_research_phase_artifact(
                    job["job_id"], token, phase, int(job.get("attempts", 1)),
                    dependency_hashes=dependency_hashes,
                    worker_id=self.worker_id,
                )

            result = runner(symbol=job["symbol"], timeframe=job["timeframe"],
                            limit=job["candle_limit"], cancel_check=cancel_check,
                            progress_callback=progress_callback,
                            artifact_callback=artifact_callback,
                            artifact_loader=artifact_loader)
            heartbeat_stop.set()
            heartbeat_thread.join(timeout=1)
            if lease_lost.is_set():
                self._record_lease_lost(job["job_id"], "Heartbeat could not renew the lease.")
                self._record(_last_job_at=datetime.now(timezone.utc).isoformat())
                return
            try:
                complete_research_job(job["job_id"], token, result, worker_id=self.worker_id)
            except ValueError as exc:
                if "lease" in str(exc).lower():
                    self._record_lease_lost(job["job_id"], str(exc))
                    return
                raise
            self._event("job_completed", {"job_id": job["job_id"]})
            self._increment("_jobs_completed")
            self._record(_last_job_at=datetime.now(timezone.utc).isoformat())
        except ResearchJobCancelled as exc:
            heartbeat_stop.set()
            heartbeat_thread.join(timeout=1)
            if lease_lost.is_set():
                self._record_lease_lost(job["job_id"], "Worker stopped after lease renewal failed.")
                self._record(_last_job_at=datetime.now(timezone.utc).isoformat())
                return
            try:
                outcome = complete_research_job(
                    job["job_id"], token,
                    {"status": "cancelled", "reason": str(exc), "checkpoint": job.get("checkpoint", {})},
                    worker_id=self.worker_id,
                )
                self._event("job_cancelled", {"job_id": job["job_id"], "status": outcome["status"]})
            except ValueError as failure:
                if "lease" in str(failure).lower():
                    self._record_lease_lost(job["job_id"], str(failure))
                else:
                    self._record(_last_error=str(failure)[:300])
            return
        except Exception as exc:
            heartbeat_stop.set()
            heartbeat_thread.join(timeout=1)
            if lease_lost.is_set() or (isinstance(exc, ValueError) and "lease" in str(exc).lower()):
                self._record_lease_lost(job["job_id"], str(exc))
                self._record(_last_error=str(exc)[:300])
                return
            try:
                outcome = fail_research_job(job["job_id"], token, str(exc), worker_id=self.worker_id)
                self._event("job_failed", {"job_id": job["job_id"], "status": outcome["status"],
                                           "error": str(exc)[:200]}, "warning")
                if outcome["status"] == "failed":
                    self._increment("_jobs_failed")
            except Exception as failure:
                if isinstance(failure, ValueError) and "lease" in str(failure).lower():
                    self._record_lease_lost(job["job_id"], str(failure))
                else:
                    self._record(_last_error=str(failure)[:300])
                    logger.exception("Could not persist research job failure")
            self._record(_last_error=str(exc)[:300])
            logger.exception("Research job %s failed", job["job_id"])
        finally:
            heartbeat_stop.set()
            heartbeat_thread.join(timeout=1)
            with self._lock:
                self._active_jobs.pop(job["job_id"], None)

    def _registry_heartbeat_loop(self) -> None:
        while not self._stop.wait(self.heartbeat_interval_seconds):
            try:
                heartbeat_research_worker(self.worker_id)
            except Exception as exc:
                self._record(_last_error=str(exc)[:300])
                try:
                    record_research_worker_event(self.worker_id, "registry_heartbeat_failed",
                                                  {"error": str(exc)[:200]}, "warning")
                except Exception:
                    logger.exception("Could not record worker heartbeat failure")
                logger.warning("Research worker registry heartbeat failed: %s", exc)
                self._registry_healthy.clear()
                self._event("registry_unhealthy_stop", {"reason": str(exc)[:200]}, "error")
                self._stop.set()
                return

    def _claim_job(self) -> dict | None:
        return claim_research_job(lease_seconds=self.lease_seconds, worker_id=self.worker_id,
                                  max_active_jobs=self.worker_count)

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            try:
                if not self._registry_healthy.is_set():
                    self._stop.wait(self.poll_interval_seconds)
                    continue
                job = self._claim_job()
                if job is None:
                    self._stop.wait(self.poll_interval_seconds)
                    continue
                self._increment("_jobs_claimed")
                self._event("job_claimed", {"job_id": job["job_id"]})
                self._run_job(job)
            except Exception as exc:
                self._record(_last_error=str(exc)[:300])
                try:
                    record_research_worker_event(self.worker_id, "worker_loop_error",
                                                  {"error": str(exc)[:200]}, "error")
                except Exception:
                    logger.exception("Could not record worker loop failure")
                logger.exception("Research worker loop error")
                self._stop.wait(self.poll_interval_seconds)


research_worker_manager = ResearchWorkerManager()

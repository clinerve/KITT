from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone

from app.services.research_scheduler import get_schedules, run_scheduled_research

logger = logging.getLogger(__name__)


class ResearchScheduleWorker:
    """Persistent in-process poller for research and virtual position monitoring."""

    def __init__(self, poll_interval_seconds: float = 15.0, candle_limit: int = 500):
        if not 5 <= float(poll_interval_seconds) <= 300:
            raise ValueError("poll interval must be between 5 and 300 seconds.")
        if not 100 <= int(candle_limit) <= 2000:
            raise ValueError("candle limit must be between 100 and 2000.")
        self.poll_interval_seconds = float(poll_interval_seconds)
        self.candle_limit = int(candle_limit)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._last_poll_at: str | None = None
        self._last_successful_poll_at: str | None = None
        self._last_error: str | None = None
        self._cycles_started = 0
        self._cycles_failed = 0
        self._position_monitor_cycles = 0
        self._position_monitor_failures = 0
        self._last_position_monitor_at: str | None = None
        self._last_position_monitor_result: dict | None = None

    def start(self) -> dict:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return self.status()
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._run,
                name="kitt-research-schedule-worker",
                daemon=True,
            )
            self._thread.start()
        return self.status()

    def stop(self, timeout_seconds: float = 10.0) -> dict:
        self._stop.set()
        thread = self._thread
        if thread:
            thread.join(max(0.0, float(timeout_seconds)))
        return self.status()

    def status(self) -> dict:
        thread = self._thread
        return {
            "enabled": True,
            "running": bool(thread and thread.is_alive()),
            "poll_interval_seconds": self.poll_interval_seconds,
            "last_poll_at": self._last_poll_at,
            "last_successful_poll_at": self._last_successful_poll_at,
            "last_error": self._last_error,
            "cycles_started": self._cycles_started,
            "cycles_failed": self._cycles_failed,
            "position_monitor_cycles": self._position_monitor_cycles,
            "position_monitor_failures": self._position_monitor_failures,
            "last_position_monitor_at": self._last_position_monitor_at,
            "last_position_monitor_result": self._last_position_monitor_result,
            "research_only": True,
            "broker_orders_enabled": False,
        }

    def poll_once(self) -> dict:
        schedules = get_schedules()
        due_attempts = []
        for schedule in schedules:
            if not schedule.get("enabled"):
                continue
            try:
                result = run_scheduled_research(
                    schedule["symbol"],
                    schedule["timeframe"],
                    self.candle_limit,
                )
                self._cycles_started += 1
                due_attempts.append({
                    "symbol": schedule["symbol"],
                    "timeframe": schedule["timeframe"],
                    "status": "completed",
                    "result": result,
                })
            except ValueError as exc:
                message = str(exc)
                if "interval has not elapsed" not in message:
                    logger.info("Schedule %s/%s not run: %s",
                                schedule["symbol"], schedule["timeframe"], message)
                due_attempts.append({
                    "symbol": schedule["symbol"],
                    "timeframe": schedule["timeframe"],
                    "status": "not_due" if "interval has not elapsed" in message else "blocked",
                    "reason": message,
                })
            except Exception as exc:
                self._cycles_failed += 1
                self._last_error = str(exc)[:300]
                logger.exception("Scheduled research cycle failed for %s/%s",
                                 schedule["symbol"], schedule["timeframe"])
                due_attempts.append({
                    "symbol": schedule["symbol"],
                    "timeframe": schedule["timeframe"],
                    "status": "failed",
                    "reason": str(exc)[:200],
                })

        position_monitor_failed = False
        try:
            from app.services.demo_position_monitor import monitor_current_demo_account_positions
            self._last_position_monitor_result = monitor_current_demo_account_positions()
            self._position_monitor_cycles += 1
            self._last_position_monitor_at = datetime.now(timezone.utc).isoformat()
        except Exception as exc:
            position_monitor_failed = True
            self._position_monitor_failures += 1
            self._last_error = str(exc)[:300]
            logger.exception("Scheduled virtual position monitoring failed")

        self._last_poll_at = datetime.now(timezone.utc).isoformat()
        if not any(item.get("status") == "failed" for item in due_attempts) and not position_monitor_failed:
            self._last_successful_poll_at = self._last_poll_at
            self._last_error = None
        return {"checked": len(schedules), "attempts": due_attempts}

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.poll_once()
            except Exception as exc:
                self._last_error = str(exc)[:300]
                self._cycles_failed += 1
                logger.exception("Research schedule poll failed")
            self._stop.wait(self.poll_interval_seconds)


research_schedule_worker = ResearchScheduleWorker()

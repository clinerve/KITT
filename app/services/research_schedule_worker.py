from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone

from app.services.research_scheduler import get_schedules, run_scheduled_research

logger = logging.getLogger(__name__)


def _quick_demo_market_source() -> str | None:
    """Return the selected, authenticated MT5 feed identity; never guess a source."""
    from app.live.accounts import get_profile_broker
    from app.live.bridge import get_bridge_status

    binding = get_profile_broker("default")
    broker = str(binding.get("broker") or "").upper()
    account_id = str(binding.get("account_id") or "")
    if broker not in {"EXNESS", "HEADWAY"} or not account_id:
        return None

    bridge = get_bridge_status("default")
    if (
        bridge.get("connected") is not True
        or bridge.get("authenticated") is not True
        or bridge.get("broker") != broker
        or str(bridge.get("account_id") or "") != account_id
    ):
        return None
    return f"mt5_bridge:{broker.lower()}:{account_id}"


def _dispatch_quick_demo_setup(setup: dict | None, *, source: str | None) -> dict:
    """Dispatch only into an active VIRTUAL_DEMO Quick Trading session."""
    if not isinstance(setup, dict) or not setup.get("id") or setup.get("status") != "PENDING":
        return {"status": "skipped", "reason": "No persisted PENDING replacement setup."}
    if not source:
        return {"status": "market_source_unavailable", "broker_orders_enabled": False}
    if setup.get("source") != source:
        return {
            "status": "market_source_mismatch",
            "setup_source": setup.get("source"),
            "selected_source": source,
            "broker_orders_enabled": False,
        }

    from app.services.demo_account import get_account
    from app.services.quick_trading import get_active_quick_session

    account = get_account()
    if not account or not account.get("enabled"):
        return {"status": "no_active_demo_account", "broker_orders_enabled": False}

    session = get_active_quick_session(account["id"])
    if (
        not session
        or session.get("status") != "RUNNING"
        or session.get("execution_mode") != "VIRTUAL_DEMO"
    ):
        return {"status": "no_running_virtual_demo_session", "broker_orders_enabled": False}

    from app.services.quick_demo_runtime import quick_demo_session_feed_ready
    ready, feeds = quick_demo_session_feed_ready(session["id"], source=source)
    if not ready:
        return {
            "status": "session_positions_unmonitored",
            "session_id": session["id"],
            "feeds": feeds,
            "broker_orders_enabled": False,
        }

    from app.services.demo_sizing_profile import get_profile
    from app.services.demo_pending_queue import submit_demo_setup

    try:
        profile = get_profile(account["id"])
    except ValueError as error:
        return {
            "status": "sizing_profile_unavailable",
            "reason": str(error),
            "broker_orders_enabled": False,
        }
    if not profile.get("enabled"):
        return {"status": "sizing_profile_disabled", "broker_orders_enabled": False}

    try:
        result = submit_demo_setup(
            setup_id=setup["id"],
            quantity=float(profile["quantity"]),
            leverage=int(profile["leverage"]),
            account_id=account["id"],
            quick_session_id=session["id"],
            expected_source=source,
        )
    except ValueError as error:
        return {
            "status": "not_dispatched",
            "setup_id": setup["id"],
            "session_id": session["id"],
            "reason": str(error),
            "broker_orders_enabled": False,
        }

    return {
        "status": "dispatched" if result.get("status") in {"PROCESSED", "RECEIVED"} else "rejected",
        "setup_id": setup["id"],
        "session_id": session["id"],
        "account_id": account["id"],
        "result": result,
        "execution_mode": "VIRTUAL_DEMO_ONLY",
        "broker_orders_enabled": False,
    }


class ResearchScheduleWorker:
    """Persistent poller for research, Quick Demo sessions and virtual positions."""

    def __init__(self, poll_interval_seconds: float = 5.0, candle_limit: int = 500):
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
        self._quick_demo_cycles = 0
        self._quick_demo_failures = 0
        self._last_quick_demo_at: str | None = None
        self._last_quick_demo_result: dict | None = None
        self._broker_quick_cycles = 0
        self._broker_quick_failures = 0
        self._last_broker_quick_at: str | None = None
        self._last_broker_quick_result: dict | None = None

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
            "quick_demo_cycles": self._quick_demo_cycles,
            "quick_demo_failures": self._quick_demo_failures,
            "broker_quick_cycles": self._broker_quick_cycles,
            "broker_quick_failures": self._broker_quick_failures,
            "last_broker_quick_at": self._last_broker_quick_at,
            "last_broker_quick_result": self._last_broker_quick_result,
            "broker_quick_session_management_enabled": True,
            "broker_position_closure_enabled": True,
            "last_quick_demo_at": self._last_quick_demo_at,
            "last_quick_demo_result": self._last_quick_demo_result,
            "research_only": False,
            "research_and_demo_management_enabled": True,
            "virtual_demo_enabled": True,
            "broker_orders_enabled": False,
            "broker_position_management_enabled": True,
        }

    def poll_once(self) -> dict:
        schedules = get_schedules()
        try:
            market_source = _quick_demo_market_source()
        except Exception as exc:
            market_source = None
            logger.warning("Authenticated Quick Demo market source unavailable: %s", str(exc)[:200])
        quick_demo_failed = False
        try:
            from app.services.quick_demo_runtime import process_active_quick_demo_sessions

            self._last_quick_demo_result = process_active_quick_demo_sessions(source=market_source)
            self._quick_demo_cycles += 1
            self._last_quick_demo_at = datetime.now(timezone.utc).isoformat()
            if any(
                item.get("status") == "error" or item.get("blocked_symbols")
                for item in self._last_quick_demo_result.get("results", [])
            ):
                quick_demo_failed = True
                self._quick_demo_failures += 1
                self._last_error = "One or more Quick Demo sessions could not be fully monitored."
        except Exception as exc:
            quick_demo_failed = True
            self._quick_demo_failures += 1
            self._last_error = str(exc)[:300]
            logger.exception("Scheduled Quick Demo session processing failed")

        broker_quick_failed = False
        try:
            from app.services.quick_session_ownership import process_active_quick_broker_sessions

            self._last_broker_quick_result = process_active_quick_broker_sessions()
            self._broker_quick_cycles += 1
            self._last_broker_quick_at = datetime.now(timezone.utc).isoformat()
            if any(item.get("status") == "error" for item in self._last_broker_quick_result.get("results", [])):
                broker_quick_failed = True
                self._broker_quick_failures += 1
                self._last_error = "One or more broker-bound Quick sessions could not be reconciled or managed."
        except Exception as exc:
            broker_quick_failed = True
            self._broker_quick_failures += 1
            self._last_error = str(exc)[:300]
            self._last_broker_quick_result = {"status": "error", "error": str(exc)[:250]}
            logger.exception("Scheduled broker Quick session processing failed")

        due_attempts = []
        schedule_blocked = False
        for schedule in schedules:
            if not schedule.get("enabled"):
                continue
            if not market_source:
                schedule_blocked = True
                due_attempts.append({
                    "symbol": schedule["symbol"],
                    "timeframe": schedule["timeframe"],
                    "status": "blocked",
                    "reason": "Authenticated MT5 market source is unavailable; research and setup state changes are paused.",
                    "quick_demo_dispatch": {
                        "status": "market_source_unavailable",
                        "broker_orders_enabled": False,
                    },
                })
                continue
            try:
                result = run_scheduled_research(
                    schedule["symbol"],
                    schedule["timeframe"],
                    self.candle_limit,
                    source=market_source,
                )
                setup_monitor = result.get("setup_monitor") if isinstance(result, dict) else None
                replacement = setup_monitor.get("replacement") if isinstance(setup_monitor, dict) else None
                dispatch_result = (
                    {
                        "status": "blocked",
                        "reason": "Quick Demo session management failed; new entries are paused.",
                        "broker_orders_enabled": False,
                    }
                    if quick_demo_failed
                    else _dispatch_quick_demo_setup(replacement, source=market_source)
                )
                self._cycles_started += 1
                due_attempts.append({
                    "symbol": schedule["symbol"],
                    "timeframe": schedule["timeframe"],
                    "status": "completed",
                    "result": result,
                    "quick_demo_dispatch": dispatch_result,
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

        if schedule_blocked:
            self._cycles_failed += 1
            self._last_error = "Scheduled research was blocked because the authenticated MT5 market source is unavailable."

        position_monitor_failed = False
        try:
            from app.services.demo_position_monitor import monitor_current_demo_account_positions
            self._last_position_monitor_result = monitor_current_demo_account_positions(source=market_source)
            self._position_monitor_cycles += 1
            self._last_position_monitor_at = datetime.now(timezone.utc).isoformat()
            if (
                self._last_position_monitor_result.get("status")
                in {"blocked_by_market_data", "partially_monitored"}
                and int(self._last_position_monitor_result.get("positions_checked", 0)) > 0
            ):
                position_monitor_failed = True
                self._position_monitor_failures += 1
                self._last_error = "One or more virtual Demo positions could not be monitored from a fresh authenticated feed."
        except Exception as exc:
            position_monitor_failed = True
            self._position_monitor_failures += 1
            self._last_error = str(exc)[:300]
            logger.exception("Scheduled virtual position monitoring failed")

        self._last_poll_at = datetime.now(timezone.utc).isoformat()
        if (
            not any(item.get("status") == "failed" for item in due_attempts)
            and not position_monitor_failed
            and not quick_demo_failed
            and not broker_quick_failed
            and not schedule_blocked
        ):
            self._last_successful_poll_at = self._last_poll_at
            self._last_error = None
        return {
            "checked": len(schedules),
            "attempts": due_attempts,
            "quick_demo": self._last_quick_demo_result,
            "broker_quick": self._last_broker_quick_result,
            "position_monitor": self._last_position_monitor_result,
        }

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

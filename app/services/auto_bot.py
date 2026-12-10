from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.services.orchestrator import run_research_cycle
from app.services.live_market_feed import ingest_market_data
from app.services.demo_account import get_account, account_metrics, list_demo_positions
from app.services.strategy import get_strategy_analysis

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "storage" / "kitt.db"
SECTIONS = {"QUICK_TRADING", "POSITION_TRADING", "PORTFOLIO"}
SYMBOLS = {"EURUSD", "XAUUSD"}
TIMEFRAMES = {"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"}
DEFAULT_CONFIG = {
    "enabled": False,
    "section": "QUICK_TRADING",
    "symbols": ["EURUSD", "XAUUSD"],
    "quick_timeframe": "M5",
    "position_timeframe": "H1",
    "portfolio_enabled": True,
    "cycle_interval_seconds": 60,
    "session_profit_target": 0.0,
    "session_loss_limit": 0.0,
    "max_open_positions": 3,
    "mode": "MONITOR_ONLY",
}
_cycle_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def initialise_auto_bot():
    with _connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS kitt_auto_bot_config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                config_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS kitt_auto_bot_sessions (
                session_id TEXT PRIMARY KEY,
                section TEXT NOT NULL,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                ended_at TEXT,
                summary_json TEXT NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS kitt_auto_bot_cycles (
                cycle_id TEXT PRIMARY KEY,
                section TEXT NOT NULL,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                completed_at TEXT,
                reports_json TEXT NOT NULL,
                error TEXT
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_auto_bot_cycles_started
            ON kitt_auto_bot_cycles(started_at)
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS kitt_auto_bot_worker_lease (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                lease_token TEXT NOT NULL,
                expires_at TEXT NOT NULL
            )
        """)
        row = db.execute(
            "SELECT id FROM kitt_auto_bot_config WHERE id = 1"
        ).fetchone()
        if not row:
            db.execute(
                "INSERT INTO kitt_auto_bot_config (id, config_json, updated_at) VALUES (1, ?, ?)",
                (json.dumps(DEFAULT_CONFIG, sort_keys=True), _now()),
            )


def get_auto_bot_config() -> dict:
    initialise_auto_bot()
    with _connect() as db:
        row = db.execute(
            "SELECT config_json, updated_at FROM kitt_auto_bot_config WHERE id = 1"
        ).fetchone()
    return {**json.loads(row["config_json"]), "updated_at": row["updated_at"]}


def update_auto_bot_config(payload: dict) -> dict:
    current = get_auto_bot_config()
    candidate = {key: current[key] for key in DEFAULT_CONFIG}
    candidate.update({key: value for key, value in payload.items() if key in DEFAULT_CONFIG})

    candidate["section"] = str(candidate["section"]).upper()
    candidate["mode"] = str(candidate["mode"]).upper()
    candidate["symbols"] = sorted({str(s).upper() for s in candidate["symbols"]})

    if candidate["section"] not in SECTIONS:
        raise ValueError("Unknown Auto Bot section.")
    if candidate["mode"] != "MONITOR_ONLY":
        raise ValueError("This build supports MONITOR_ONLY operation only.")
    if not candidate["symbols"] or not set(candidate["symbols"]).issubset(SYMBOLS):
        raise ValueError("Select one or more supported symbols.")
    for key in ("quick_timeframe", "position_timeframe"):
        candidate[key] = str(candidate[key]).upper()
        if candidate[key] not in TIMEFRAMES:
            raise ValueError(f"Unsupported {key}.")
    interval = int(candidate["cycle_interval_seconds"])
    if not 15 <= interval <= 3600:
        raise ValueError("Cycle interval must be between 15 and 3600 seconds.")
    candidate["cycle_interval_seconds"] = interval
    candidate["max_open_positions"] = int(candidate["max_open_positions"])
    if not 1 <= candidate["max_open_positions"] <= 10:
        raise ValueError("Maximum open paper positions must be between 1 and 10.")
    for key in ("session_profit_target", "session_loss_limit"):
        candidate[key] = float(candidate[key])
        if candidate[key] < 0:
            raise ValueError(f"{key} cannot be negative.")
    candidate["enabled"] = bool(candidate["enabled"])
    candidate["portfolio_enabled"] = bool(candidate["portfolio_enabled"])

    with _connect() as db:
        db.execute(
            "UPDATE kitt_auto_bot_config SET config_json = ?, updated_at = ? WHERE id = 1",
            (json.dumps(candidate, sort_keys=True), _now()),
        )
    return get_auto_bot_config()


def start_session(section: str | None = None) -> dict:
    config = get_auto_bot_config()
    selected = (section or config["section"]).upper()
    if selected not in SECTIONS:
        raise ValueError("Unknown Auto Bot section.")
    update_auto_bot_config({"enabled": True, "section": selected})
    session_id = str(uuid.uuid4())
    with _connect() as db:
        db.execute(
            "UPDATE kitt_auto_bot_sessions SET status = 'STOPPED', ended_at = ? WHERE status = 'RUNNING'",
            (_now(),),
        )
        db.execute(
            "INSERT INTO kitt_auto_bot_sessions (session_id, section, status, started_at, summary_json) VALUES (?, ?, 'RUNNING', ?, ?)",
            (session_id, selected, _now(), json.dumps({"paper_only": True, "orders_created": 0})),
        )
    return get_active_session()


def stop_session(reason: str = "Operator stopped session") -> dict | None:
    with _connect() as db:
        row = db.execute(
            "SELECT session_id, summary_json FROM kitt_auto_bot_sessions WHERE status = 'RUNNING' ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
        if not row:
            update_auto_bot_config({"enabled": False})
            return None
        summary = json.loads(row["summary_json"])
        summary["stop_reason"] = str(reason)[:250]
        db.execute(
            "UPDATE kitt_auto_bot_sessions SET status = 'STOPPED', ended_at = ?, summary_json = ? WHERE session_id = ?",
            (_now(), json.dumps(summary, sort_keys=True), row["session_id"]),
        )
    update_auto_bot_config({"enabled": False})
    return get_active_session()


def get_active_session() -> dict | None:
    initialise_auto_bot()
    with _connect() as db:
        row = db.execute(
            "SELECT * FROM kitt_auto_bot_sessions WHERE status = 'RUNNING' ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
    if not row:
        return None
    item = dict(row)
    item["summary"] = json.loads(item.pop("summary_json"))
    return item


def list_auto_bot_cycles(limit: int = 25) -> list[dict]:
    initialise_auto_bot()
    limit = max(1, min(int(limit), 100))
    with _connect() as db:
        rows = db.execute(
            "SELECT * FROM kitt_auto_bot_cycles ORDER BY started_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["reports"] = json.loads(item.pop("reports_json"))
        result.append(item)
    return result


def _acquire_worker_lease(token: str) -> bool:
    now = _now()
    expires = (datetime.now(timezone.utc).timestamp() + 3600)
    expires_at = datetime.fromtimestamp(expires, timezone.utc).isoformat()
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT lease_token, expires_at FROM kitt_auto_bot_worker_lease WHERE id = 1").fetchone()
        if row and row["expires_at"] > now:
            return False
        db.execute(
            "INSERT INTO kitt_auto_bot_worker_lease (id, lease_token, expires_at) VALUES (1, ?, ?) ON CONFLICT(id) DO UPDATE SET lease_token = excluded.lease_token, expires_at = excluded.expires_at",
            (token, expires_at),
        )
    return True


def _release_worker_lease(token: str):
    with _connect() as db:
        db.execute(
            "DELETE FROM kitt_auto_bot_worker_lease WHERE id = 1 AND lease_token = ?",
            (token,),
        )


def run_auto_bot_cycle() -> dict:
    if not _cycle_lock.acquire(blocking=False):
        return {"status": "skipped", "reason": "A monitoring cycle is already running."}
    lease_token = str(uuid.uuid4())
    if not _acquire_worker_lease(lease_token):
        _cycle_lock.release()
        return {"status": "skipped", "reason": "Another KITT worker holds the monitoring lease."}
    cycle_id = str(uuid.uuid4())
    started_at = _now()
    section = "UNKNOWN"
    reports: list[dict[str, Any]] = []
    status = "completed"
    error = None
    try:
        config = get_auto_bot_config()
        section = config["section"]
        if not config["enabled"]:
            status = "disabled"
        elif section == "PORTFOLIO":
            account = get_account()
            if account:
                metrics = account_metrics(account["id"])
                positions = list_demo_positions(account["id"])
                reports.append({
                    "portfolio_status": "available",
                    "account_id": account["id"],
                    "metrics": metrics,
                    "open_positions": positions,
                    "new_orders_created": 0,
                    "execution_policy": "MONITOR_ONLY",
                })
            else:
                status = "partial"
                reports.append({
                    "portfolio_status": "unavailable",
                    "reason": "No active virtual demo account is configured.",
                })
        else:
            timeframe = (
                config["quick_timeframe"]
                if section == "QUICK_TRADING"
                else config["position_timeframe"]
            )
            for symbol in config["symbols"]:
                try:
                    feed = ingest_market_data(
                        symbol=symbol,
                        timeframe=timeframe,
                        limit=500,
                    )
                    if feed.get("status") != "healthy":
                        status = "partial"
                        reports.append({
                            "symbol": symbol,
                            "timeframe": timeframe,
                            "feed_status": feed.get("status"),
                            "research_status": "skipped",
                            "reason": "Feed quality is not healthy; analysis was withheld.",
                        })
                        continue

                    report = run_research_cycle(
                        symbol=symbol,
                        timeframe=timeframe,
                        limit=500,
                    )

                    # Evaluate KITT's existing strategy against the freshly
                    # ingested dataset. This is a research classification only:
                    # no order is constructed and no position is opened.
                    strategy = get_strategy_analysis(
                        symbol=symbol,
                        timeframe=timeframe,
                        limit=500,
                    )
                    signal = strategy.get("signal", "no_signal")
                    strategy_decision = {
                        "status": strategy.get("status", "unknown"),
                        "strategy": strategy.get("strategy"),
                        "version": strategy.get("version"),
                        "signal": signal,
                        "timestamp": strategy.get("timestamp"),
                        "metrics": strategy.get("metrics", {}),
                        "reasons": strategy.get("reasons", []),
                        "execution_enabled": False,
                        "decision": "research_only",
                        "risk_gate": "not_authorised_for_execution",
                        "reason": (
                            "Auto Bot remains MONITOR_ONLY. Strategy output is "
                            "recorded for review; no paper or broker order is created."
                        ),
                    }
                    reports.append({
                        "symbol": symbol,
                        "timeframe": timeframe,
                        "feed_status": feed.get("status"),
                        "latest_candle": feed.get("latest_timestamp"),
                        "research_status": report.get("status"),
                        "module_count": report.get("module_count", 0),
                        "error_count": report.get("error_count", 0),
                        "strategy_decision": strategy_decision,
                        "execution_policy": {
                            "mode": "MONITOR_ONLY",
                            "paper_orders_created": 0,
                            "broker_orders_enabled": False,
                        },
                    })
                    if report.get("status") != "completed" or strategy.get("status") != "ready":
                        status = "partial"
                except Exception as exc:
                    status = "partial"
                    reports.append({
                        "symbol": symbol,
                        "timeframe": timeframe,
                        "research_status": "failed",
                        "error": str(exc)[:300],
                    })
    except Exception as exc:
        status = "failed"
        error = str(exc)[:500]
    finally:
        completed_at = _now()
        with _connect() as db:
            db.execute(
                "INSERT INTO kitt_auto_bot_cycles (cycle_id, section, status, started_at, completed_at, reports_json, error) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (cycle_id, section, status, started_at, completed_at, json.dumps(reports, sort_keys=True), error),
            )
        _release_worker_lease(lease_token)
        _cycle_lock.release()
    return {
        "cycle_id": cycle_id,
        "section": section,
        "status": status,
        "started_at": started_at,
        "completed_at": completed_at,
        "reports": reports,
        "error": error,
        "execution_policy": "MONITOR_ONLY; no orders are created",
    }


class AutoBotWorker:
    def __init__(self):
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="kitt-auto-bot-monitor",
            daemon=True,
        )
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3)

    def _run(self):
        while not self._stop.is_set():
            try:
                config = get_auto_bot_config()
                if config["enabled"]:
                    run_auto_bot_cycle()
                    interval = config["cycle_interval_seconds"]
                else:
                    interval = 5
            except Exception:
                interval = 5
            self._stop.wait(interval)


auto_bot_worker = AutoBotWorker()

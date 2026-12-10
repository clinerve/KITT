"""Persistent Auto Bot session controller.

This module owns activation, session-profit latching and entry/management state.
It intentionally does not place broker orders. DEMO execution is routed through
KITT's existing virtual-demo queue; LIVE remains blocked until its adapter and
risk/reconciliation gates are implemented.
"""
from __future__ import annotations

import json
import math
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DATABASE_PATH = ROOT / "storage" / "kitt.db"
SUPPORTED_SYMBOLS = {"EURUSD", "XAUUSD"}
SUPPORTED_MODES = {"QUICK", "POSITION"}
ACTIVE_STATES = {"RUNNING", "MANAGE_ONLY", "STOPPING"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect() -> sqlite3.Connection:
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(DATABASE_PATH), timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("PRAGMA busy_timeout = 30000")
    return db


def initialise_auto_bot_schema() -> None:
    with _connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS kitt_auto_bot_sessions (
                id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL,
                environment TEXT NOT NULL CHECK(environment IN ('DEMO','LIVE')),
                mode TEXT NOT NULL CHECK(mode IN ('QUICK','POSITION')),
                symbol TEXT NOT NULL CHECK(symbol IN ('EURUSD','XAUUSD')),
                timeframe TEXT NOT NULL,
                target_profit REAL,
                starting_equity REAL NOT NULL,
                state TEXT NOT NULL CHECK(state IN (
                    'RUNNING','MANAGE_ONLY','STOPPING','COMPLETED','STOPPED','BLOCKED'
                )),
                stop_reason TEXT,
                target_reached_at TEXT,
                config_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        db.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_auto_bot_one_active_session
            ON kitt_auto_bot_sessions(account_id)
            WHERE state IN ('RUNNING','MANAGE_ONLY','STOPPING')
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_auto_bot_sessions_state
            ON kitt_auto_bot_sessions(state, updated_at)
        """)


def _session(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    result = dict(row)
    result["config"] = json.loads(result.pop("config_json") or "{}")
    result["can_open_new_positions"] = result["state"] == "RUNNING"
    result["management_only"] = result["state"] in {"MANAGE_ONLY", "STOPPING"}
    return result


def get_auto_bot_session(session_id: str) -> dict[str, Any] | None:
    initialise_auto_bot_schema()
    with _connect() as db:
        row = db.execute(
            "SELECT * FROM kitt_auto_bot_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    return _session(row)


def get_active_auto_bot_session(account_id: str) -> dict[str, Any] | None:
    initialise_auto_bot_schema()
    with _connect() as db:
        row = db.execute("""
            SELECT * FROM kitt_auto_bot_sessions
            WHERE account_id = ? AND state IN ('RUNNING','MANAGE_ONLY','STOPPING')
            ORDER BY created_at DESC LIMIT 1
        """, (account_id,)).fetchone()
    return _session(row)


def start_auto_bot_session(
    *,
    account_id: str,
    environment: str,
    mode: str,
    symbol: str,
    timeframe: str,
    target_profit: float | None = None,
    max_open_positions: int = 1,
    max_session_loss: float | None = None,
) -> dict[str, Any]:
    """Start a persisted DEMO session after account, permission and sizing gates."""
    from app.services.demo_account import account_metrics, get_account
    from app.services.demo_sizing_profile import get_profile
    from app.services.trading_control import autonomous_demo_allowed

    environment = str(environment).strip().upper()
    mode = str(mode).strip().upper()
    symbol = str(symbol).strip().upper()
    timeframe = str(timeframe).strip().upper()

    if environment != "DEMO":
        raise ValueError(
            "LIVE Auto Bot activation is blocked until authenticated broker execution, "
            "live risk gates and reconciliation are implemented."
        )
    if mode not in SUPPORTED_MODES:
        raise ValueError("Auto Bot mode must be QUICK or POSITION.")
    if symbol not in SUPPORTED_SYMBOLS:
        raise ValueError("Auto Bot supports only EURUSD and XAUUSD.")
    allowed_timeframes = (
        {"M1", "M5"} if mode == "QUICK"
        else {"M15", "M30", "H1", "H4", "D1"}
    )
    if timeframe not in allowed_timeframes:
        raise ValueError(
            f"{mode.title()} mode timeframe must be one of {', '.join(sorted(allowed_timeframes))}."
        )
    if not account_id or not str(account_id).strip():
        raise ValueError("An active DEMO account ID is required.")
    if isinstance(max_open_positions, bool) or not isinstance(max_open_positions, int) or not 1 <= max_open_positions <= 5:
        raise ValueError("Maximum open positions must be an integer from 1 to 5.")
    if target_profit is not None:
        target_profit = float(target_profit)
        if not math.isfinite(target_profit) or target_profit <= 0:
            raise ValueError("Session profit target must be a finite positive amount.")
    if mode == "QUICK" and target_profit is None:
        raise ValueError("Quick Trading requires a monetary session-profit target.")
    if max_session_loss is not None:
        max_session_loss = float(max_session_loss)
        if not math.isfinite(max_session_loss) or max_session_loss <= 0:
            raise ValueError("Session loss limit must be a finite positive amount.")

    account = get_account(account_id)
    if not account or not account.get("enabled"):
        raise ValueError("The selected DEMO account is not active.")
    if not autonomous_demo_allowed():
        raise ValueError("Enable AUTONOMOUS_DEMO permission before activating Auto Bot.")
    profile = get_profile(account_id)
    if not profile.get("enabled"):
        raise ValueError("Enable and save the DEMO sizing profile before activating Auto Bot.")
    if int(profile["max_concurrent_positions"]) < max_open_positions:
        raise ValueError(
            "Auto Bot position limit cannot exceed the enabled DEMO sizing profile limit."
        )

    metrics = account_metrics(account_id)
    if not math.isfinite(float(metrics["equity"])) or float(metrics["equity"]) <= 0:
        raise ValueError("DEMO account equity is invalid; Auto Bot cannot start.")

    session_id = str(uuid.uuid4())
    timestamp = _now()
    config = {
        "max_open_positions": max_open_positions,
        "max_session_loss": max_session_loss,
        "sizing_profile": {
            "quantity": float(profile["quantity"]),
            "leverage": int(profile["leverage"]),
        },
        "entry_policy": "QUICK" if mode == "QUICK" else "SELECTIVE_POSITION",
        "profit_target_policy": "LATCH_MANAGE_ONLY" if mode == "QUICK" else "NOT_APPLICABLE",
        "stalled_trade_policy": {
            "lookback_closed_candles": 5,
            "minimum_favourable_excursion_r": 0.10,
            "maximum_loss_to_allow_early_exit_r": 0.25,
        },
    }

    initialise_auto_bot_schema()
    try:
        with _connect() as db:
            db.execute("BEGIN IMMEDIATE")
            active = db.execute("""
                SELECT id FROM kitt_auto_bot_sessions
                WHERE account_id = ? AND state IN ('RUNNING','MANAGE_ONLY','STOPPING')
                LIMIT 1
            """, (account_id,)).fetchone()
            if active:
                raise ValueError("An Auto Bot session is already active for this account.")
            db.execute("""
                INSERT INTO kitt_auto_bot_sessions (
                    id, account_id, environment, mode, symbol, timeframe,
                    target_profit, starting_equity, state, config_json,
                    created_at, updated_at
                ) VALUES (?, ?, 'DEMO', ?, ?, ?, ?, ?, 'RUNNING', ?, ?, ?)
            """, (
                session_id, account_id, mode, symbol, timeframe,
                target_profit, float(metrics["equity"]),
                json.dumps(config, sort_keys=True), timestamp, timestamp,
            ))
    except sqlite3.IntegrityError as error:
        raise ValueError("An Auto Bot session is already active for this account.") from error

    return get_auto_bot_session(session_id)  # type: ignore[return-value]


def evaluate_session_state(
    session_id: str,
    *,
    current_equity: float,
    open_positions: int,
) -> dict[str, Any]:
    """Latch the Quick target; after it trips, never permit another entry."""
    if isinstance(open_positions, bool) or not isinstance(open_positions, int) or open_positions < 0:
        raise ValueError("open_positions must be a non-negative integer.")
    current_equity = float(current_equity)
    if not math.isfinite(current_equity) or current_equity <= 0:
        raise ValueError("Current account equity must be finite and positive.")

    initialise_auto_bot_schema()
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM kitt_auto_bot_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if row is None:
            raise ValueError("Auto Bot session not found.")
        session = dict(row)
        state = session["state"]
        if state not in ACTIVE_STATES:
            return _session(row)  # type: ignore[return-value]

        net_session_pnl = current_equity - float(session["starting_equity"])
        config = json.loads(session["config_json"] or "{}")
        max_loss = config.get("max_session_loss")
        reason = None
        next_state = state
        target_reached_at = session["target_reached_at"]

        if state == "RUNNING" and session["mode"] == "QUICK":
            target = float(session["target_profit"])
            if net_session_pnl >= target:
                next_state = "MANAGE_ONLY"
                target_reached_at = _now()
                reason = "SESSION_PROFIT_TARGET_REACHED"
        if state == "RUNNING" and max_loss is not None and net_session_pnl <= -float(max_loss):
            next_state = "STOPPING"
            reason = "SESSION_LOSS_LIMIT_REACHED"
        if next_state in {"MANAGE_ONLY", "STOPPING"} and open_positions == 0:
            next_state = "COMPLETED" if next_state == "MANAGE_ONLY" else "STOPPED"
            reason = reason or "NO_OPEN_POSITIONS_REMAIN"
        updated = _now()
        db.execute("""
            UPDATE kitt_auto_bot_sessions
            SET state = ?, stop_reason = COALESCE(?, stop_reason),
                target_reached_at = ?, updated_at = ?
            WHERE id = ?
        """, (next_state, reason, target_reached_at, updated, session_id))
        refreshed = db.execute(
            "SELECT * FROM kitt_auto_bot_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    result = _session(refreshed)
    result["session_net_pnl"] = round(net_session_pnl, 8)
    result["open_positions"] = open_positions
    return result


def request_auto_bot_stop(session_id: str, reason: str = "USER_REQUESTED_STOP") -> dict[str, Any]:
    """Stop new entries immediately; allow existing DEMO positions to be managed."""
    initialise_auto_bot_schema()
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM kitt_auto_bot_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if row is None:
            raise ValueError("Auto Bot session not found.")
        if row["state"] not in ACTIVE_STATES:
            return _session(row)  # type: ignore[return-value]
        db.execute("""
            UPDATE kitt_auto_bot_sessions
            SET state = 'STOPPING', stop_reason = ?, updated_at = ?
            WHERE id = ?
        """, (str(reason)[:120], _now(), session_id))
        result = db.execute(
            "SELECT * FROM kitt_auto_bot_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    return _session(result)  # type: ignore[return-value]


def should_open_new_position(session: dict[str, Any] | None) -> bool:
    """Single explicit gate for every autonomous entry path."""
    return bool(
        session
        and session.get("environment") == "DEMO"
        and session.get("state") == "RUNNING"
        and session.get("can_open_new_positions") is True
    )


def evaluate_stalled_trade(
    *,
    closed_candles_since_entry: int,
    max_favourable_excursion_r: float,
    current_loss_r: float,
    lookback_candles: int = 5,
    minimum_favourable_excursion_r: float = 0.10,
    maximum_loss_to_allow_early_exit_r: float = 0.25,
) -> dict[str, Any]:
    """Return an early-exit recommendation only for stagnant, small-loss trades."""
    values = (
        max_favourable_excursion_r,
        current_loss_r,
        minimum_favourable_excursion_r,
        maximum_loss_to_allow_early_exit_r,
    )
    if any(not math.isfinite(float(value)) for value in values):
        raise ValueError("R-multiple inputs must be finite.")
    if isinstance(closed_candles_since_entry, bool) or not isinstance(closed_candles_since_entry, int) or closed_candles_since_entry < 0:
        raise ValueError("closed_candles_since_entry must be a non-negative integer.")
    if lookback_candles < 1 or minimum_favourable_excursion_r < 0 or maximum_loss_to_allow_early_exit_r < 0:
        raise ValueError("Stalled-trade policy thresholds are invalid.")
    stalled = (
        closed_candles_since_entry >= lookback_candles
        and max_favourable_excursion_r < minimum_favourable_excursion_r
        and 0 < current_loss_r <= maximum_loss_to_allow_early_exit_r
    )
    return {
        "close_recommended": stalled,
        "reason": "STALLED_SMALL_LOSS" if stalled else "HOLD_OR_NORMAL_EXIT_POLICY",
        "policy": {
            "lookback_closed_candles": lookback_candles,
            "minimum_favourable_excursion_r": minimum_favourable_excursion_r,
            "maximum_loss_to_allow_early_exit_r": maximum_loss_to_allow_early_exit_r,
        },
        "execution_authorized": False,
    }


def dispatch_auto_bot_setup(setup: dict[str, Any], session: dict[str, Any]) -> dict[str, Any]:
    """Route one setup through the active session gate and concurrency limit."""
    from app.services.demo_account import list_demo_positions
    from app.services.demo_pending_queue import submit_demo_setup

    if not should_open_new_position(session):
        return {"status": "entry_blocked", "reason": "AUTO_BOT_SESSION_NOT_ACCEPTING_ENTRIES", "session_state": session.get("state"), "broker_orders_enabled": False}
    if setup.get("symbol") != session.get("symbol"):
        return {"status": "symbol_mismatch", "broker_orders_enabled": False}
    if setup.get("timeframe") and str(setup["timeframe"]).upper() != session.get("timeframe"):
        return {"status": "timeframe_mismatch", "broker_orders_enabled": False}

    config = session.get("config") or {}
    open_positions = list_demo_positions(session["account_id"], "OPEN")
    same_symbol = [p for p in open_positions if p.get("symbol") == session["symbol"]]
    maximum = int(config.get("max_open_positions", 1))
    if len(same_symbol) >= maximum:
        return {"status": "position_limit_reached", "open_positions": len(same_symbol), "max_open_positions": maximum, "broker_orders_enabled": False}

    sizing = config.get("sizing_profile") or {}
    try:
        result = submit_demo_setup(
            setup_id=setup["id"],
            quantity=float(sizing["quantity"]),
            leverage=int(sizing["leverage"]),
            account_id=session["account_id"],
        )
    except (KeyError, TypeError, ValueError) as error:
        return {"status": "not_dispatched", "reason": str(error)[:250], "broker_orders_enabled": False}
    return {
        "status": "dispatched" if result.get("status") in {"PROCESSED", "RECEIVED"} else "rejected",
        "setup_id": setup["id"],
        "session_id": session["id"],
        "account_id": session["account_id"],
        "result": result,
        "execution_mode": "VIRTUAL_DEMO_ONLY",
        "broker_orders_enabled": False,
    }


def evaluate_auto_bot_account_session(account_id: str) -> dict[str, Any] | None:
    """Re-evaluate session P&L after fresh position marks and exits."""
    from app.services.demo_account import account_metrics, list_demo_positions

    session = get_active_auto_bot_session(account_id)
    if not session:
        return None
    metrics = account_metrics(account_id)
    positions = list_demo_positions(account_id, "OPEN")
    return evaluate_session_state(
        session["id"],
        current_equity=float(metrics["equity"]),
        open_positions=len(positions),
    )

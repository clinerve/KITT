"""Account-mode gated, risk-sized MT5 execution command queue.

KITT Live is the single MT5-connected workspace. The verified terminal account
mode (DEMO or REAL) controls execution permissions; KITT Demo remains virtual.
Every command is bound to the authenticated terminal and selected broker account.
Signal delivery remains separate from order submission.
"""
from __future__ import annotations

import json
import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from app.db.database import get_connection
from app.live.accounts import get_profile_broker
from app.live.bridge import get_bridge_deal_history, get_bridge_status
from app.live.account_risk import evaluate_account_wide_risk
from app.live.signal_delivery import _matching_terminal
from app.services.setup_lifecycle import get_setup as get_setup_lifecycle
from app.services.market_director import assess_market_entry_readiness

DEFAULT_RISK_PERCENT = 0.25
MAX_RISK_PERCENT = 0.50
MAX_MARGIN_FRACTION = 0.50

# Broker execution capability is available. Account-mode, terminal identity,
# per-strategy permissions, risk checks and MT5-side switches remain mandatory.
MAX_QUICK_POSITIONS_PER_SESSION = 10
BROKER_ORDER_SUBMISSION_ENABLED = False
QUICK_ENTRY_SUBMISSION_ENABLED = False

BROKER_COMMANDS_ENABLED = True


def _require_broker_commands_enabled() -> None:
    if not BROKER_COMMANDS_ENABLED:
        raise ValueError(
            "Broker order commands are disabled during KITT validation; "
            "MT5 telemetry and virtual Demo trading remain available."
        )


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _demo_terminal(binding: dict[str, Any], bridge: dict[str, Any]) -> bool:
    server = str(bridge.get("server") or "").strip().casefold()
    return (
        _matching_terminal(binding, bridge)
        and bridge.get("account_trade_mode") == "DEMO"
        and ("demo" in server or "trial" in server)
        and bridge.get("account_snapshot_usable") is True
        and bridge.get("trading_allowed") is True
    )


def _live_terminal(binding: dict[str, Any], bridge: dict[str, Any]) -> bool:
    """Require an authenticated, usable REAL MT5 account on its exact binding."""
    server = str(bridge.get("server") or "").strip().casefold()
    return (
        _matching_terminal(binding, bridge)
        and bridge.get("account_trade_mode") == "REAL"
        and bool(server)
        and "demo" not in server
        and "trial" not in server
        and bridge.get("account_snapshot_usable") is True
        and bridge.get("trading_allowed") is True
    )


def initialise_live_quick_permission_schema() -> None:
    with get_connection() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS live_quick_execution_permissions (
                profile_id TEXT PRIMARY KEY,
                broker TEXT NOT NULL,
                account_id TEXT NOT NULL,
                server_name TEXT NOT NULL,
                armed INTEGER NOT NULL DEFAULT 0,
                risk_percent REAL NOT NULL DEFAULT 0.25,
                armed_at TEXT,
                updated_at TEXT NOT NULL
            )
        """)


def _invalidate_pending_live_quick_entries(profile_id: str, reason: str) -> None:
    """Stop queued Live Quick entries and quarantine delivered commands for reconciliation."""
    with get_connection() as db:
        table = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mt5_execution_commands'"
        ).fetchone()
        if table is None:
            return
        now = _now().isoformat()
        db.execute("""
            UPDATE mt5_execution_commands
            SET state='EXPIRED', result_json=?, updated_at=?
            WHERE profile_id=? AND quick_session_id IS NOT NULL
              AND command_type='OPEN' AND state='QUEUED'
        """, (json.dumps({"reason": reason, "source": "LIVE_PERMISSION_DISARM"}), now, profile_id))
        db.execute("""
            UPDATE mt5_execution_commands
            SET state='UNKNOWN', result_json=?, updated_at=?
            WHERE profile_id=? AND quick_session_id IS NOT NULL
              AND command_type='OPEN' AND state='DELIVERED'
        """, (json.dumps({"reason": reason, "source": "LIVE_PERMISSION_DISARM",
                          "reconciliation_required": True}), now, profile_id))


def read_live_quick_execution_permission(
    profile_id: str, *, binding: dict[str, Any] | None = None,
    bridge: dict[str, Any] | None = None,
) -> dict[str, Any]:
    initialise_live_quick_permission_schema()
    binding = binding or get_profile_broker(profile_id)
    with get_connection() as db:
        row = db.execute(
            "SELECT * FROM live_quick_execution_permissions WHERE profile_id=?",
            (profile_id,),
        ).fetchone()
    bridge = bridge or get_bridge_status(profile_id)
    terminal_ready = (
        _live_terminal(binding, bridge)
        and bridge.get("live_entry_capable") is True
    )
    if row is None:
        return {"profile_id": profile_id, "armed": False, "risk_percent": 0.25,
                "account_mode": bridge.get("account_trade_mode", "UNKNOWN"),
                "terminal_ready": terminal_ready}
    result = dict(row)
    identity_matches = (
        result["broker"] == binding.get("broker")
        and str(result["account_id"]) == str(binding.get("account_id") or "")
        and str(result["server_name"]).casefold() == str(binding.get("server_name") or "").casefold()
    )
    mode_mismatch = bridge.get("account_trade_mode") in {"DEMO", "CONTEST"}
    if result["armed"] and (not identity_matches or mode_mismatch or bridge.get("account_trade_mode") != "REAL"):
        with get_connection() as db:
            db.execute(
                "UPDATE live_quick_execution_permissions SET armed=0, updated_at=? WHERE profile_id=?",
                (_now().isoformat(), profile_id),
            )
        result["armed"] = 0
        _invalidate_pending_live_quick_entries(
            profile_id, "The verified REAL account mode or selected account identity changed; pending Quick entries were stopped."
        )
    result["configured_armed"] = bool(result["armed"] and identity_matches)
    result["armed"] = bool(result["configured_armed"] and terminal_ready)
    result["account_mode"] = bridge.get("account_trade_mode", "UNKNOWN")
    result["terminal_ready"] = terminal_ready
    return result


def arm_live_quick_execution(
    profile_id: str, *, risk_percent: float = 0.25, armed: bool = True
) -> dict[str, Any]:
    initialise_live_quick_permission_schema()
    if not armed:
        with get_connection() as db:
            db.execute(
                "UPDATE live_quick_execution_permissions SET armed=0, updated_at=? WHERE profile_id=?",
                (_now().isoformat(), profile_id),
            )
        _invalidate_pending_live_quick_entries(
            profile_id, "Live Quick permission was disarmed; pending new entries were stopped."
        )
        return {"profile_id": profile_id, "armed": False}
    if isinstance(risk_percent, bool) or not math.isfinite(float(risk_percent)) or not 0.01 <= float(risk_percent) <= 0.25:
        raise ValueError("Live Quick risk must be between 0.01% and 0.25% per position.")
    binding = get_profile_broker(profile_id)
    bridge = get_bridge_status(profile_id)
    if not _live_terminal(binding, bridge) or bridge.get("live_entry_capable") is not True:
        raise ValueError("Live Quick permission requires a fresh authenticated REAL MT5 account and its EA REAL Quick switch.")
    now = _now().isoformat()
    with get_connection() as db:
        db.execute("""
            INSERT INTO live_quick_execution_permissions
                (profile_id, broker, account_id, server_name, armed, risk_percent, armed_at, updated_at)
            VALUES (?, ?, ?, ?, 1, ?, ?, ?)
            ON CONFLICT(profile_id) DO UPDATE SET
                broker=excluded.broker, account_id=excluded.account_id,
                server_name=excluded.server_name, armed=1,
                risk_percent=excluded.risk_percent, armed_at=excluded.armed_at,
                updated_at=excluded.updated_at
        """, (profile_id, binding["broker"], str(binding["account_id"]),
              str(binding["server_name"]), float(risk_percent), now, now))
    return {"profile_id": profile_id, "broker": binding["broker"],
            "account_id": str(binding["account_id"]), "server_name": binding["server_name"],
            "armed": True, "risk_percent": float(risk_percent), "armed_at": now}


def _demo_entry_terminal(binding: dict[str, Any], bridge: dict[str, Any]) -> bool:
    """Authorize new Demo entries only when the fresh authenticated EA reports its switch armed."""
    return _demo_terminal(binding, bridge) and bridge.get("demo_entry_armed") is True


def _execution_terminal(profile_id: str, binding: dict[str, Any], bridge: dict[str, Any]) -> bool:
    # Legacy EAs and stale/mismatched heartbeats fail closed for new entries.
    if bridge.get("account_trade_mode") == "DEMO":
        return _demo_entry_terminal(binding, bridge)
    permission = read_live_quick_execution_permission(profile_id, binding=binding, bridge=bridge)
    return bool(permission.get("armed") and _live_terminal(binding, bridge))


def _trading_terminal(profile_id: str, binding: dict[str, Any], bridge: dict[str, Any]) -> bool:
    """Authorize a broker-bound Quick session on the verified account mode."""
    return _execution_terminal(profile_id, binding, bridge)


def _position_management_terminal(profile_id: str, binding: dict[str, Any], bridge: dict[str, Any]) -> bool:
    """Permit protective position management on a verified DEMO or REAL MT5 account."""
    return _demo_terminal(binding, bridge) or _live_terminal(binding, bridge)


def _execution_risk_percent(profile_id: str, bridge: dict[str, Any]) -> float:
    if bridge.get("account_trade_mode") == "REAL":
        permission = read_live_quick_execution_permission(profile_id)
        if not permission.get("armed"):
            raise ValueError("Live Quick execution is not explicitly armed for this account.")
        return float(permission["risk_percent"])
    return DEFAULT_RISK_PERCENT


def initialise_execution_command_schema() -> None:
    with get_connection() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS mt5_execution_commands (
                command_id TEXT PRIMARY KEY,
                profile_id TEXT NOT NULL,
                signal_id TEXT NOT NULL,
                broker TEXT NOT NULL,
                account_id TEXT NOT NULL,
                server_name TEXT NOT NULL,
                terminal_id TEXT,
                command_type TEXT NOT NULL DEFAULT 'OPEN' CHECK(command_type IN ('OPEN','MODIFY','CLOSE')),
                position_ticket TEXT,
                position_identifier TEXT,
                close_volume REAL,
                position_magic INTEGER,
                position_comment TEXT,
                symbol TEXT NOT NULL CHECK(symbol IN ('EURUSD','XAUUSD')),
                direction TEXT NOT NULL CHECK(direction IN ('BUY','SELL')),
                volume REAL NOT NULL,
                entry_price REAL NOT NULL,
                max_entry_deviation REAL NOT NULL,
                stop_loss REAL NOT NULL,
                take_profit REAL NOT NULL,
                risk_percent REAL NOT NULL,
                risk_cash REAL NOT NULL,
                estimated_margin REAL NOT NULL,
                state TEXT NOT NULL CHECK(state IN
                    ('QUEUED','DELIVERED','ACCEPTED','REJECTED','UNKNOWN','EXECUTED','EXPIRED')),
                delivery_count INTEGER NOT NULL DEFAULT 0,
                terminal_ticket TEXT,
                fill_price REAL,
                filled_volume REAL,
                retcode INTEGER,
                result_json TEXT NOT NULL DEFAULT '{}',
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(profile_id, signal_id)
            )
        """)
        columns = {row["name"] for row in db.execute("PRAGMA table_info(mt5_execution_commands)").fetchall()}
        if "max_entry_deviation" not in columns:
            db.execute("ALTER TABLE mt5_execution_commands ADD COLUMN max_entry_deviation REAL NOT NULL DEFAULT 0.000001")
        if "terminal_id" not in columns:
            db.execute("ALTER TABLE mt5_execution_commands ADD COLUMN terminal_id TEXT")
        if "command_type" not in columns:
            db.execute("ALTER TABLE mt5_execution_commands ADD COLUMN command_type TEXT NOT NULL DEFAULT 'OPEN'")
        if "position_ticket" not in columns:
            db.execute("ALTER TABLE mt5_execution_commands ADD COLUMN position_ticket TEXT")
        if "close_volume" not in columns:
            db.execute("ALTER TABLE mt5_execution_commands ADD COLUMN close_volume REAL")
        if "position_identifier" not in columns:
            db.execute("ALTER TABLE mt5_execution_commands ADD COLUMN position_identifier TEXT")
        if "position_magic" not in columns:
            db.execute("ALTER TABLE mt5_execution_commands ADD COLUMN position_magic INTEGER")
        if "position_comment" not in columns:
            db.execute("ALTER TABLE mt5_execution_commands ADD COLUMN position_comment TEXT")
        if "quick_session_id" not in columns:
            db.execute("ALTER TABLE mt5_execution_commands ADD COLUMN quick_session_id TEXT")
        if "owner_strategy" not in columns:
            db.execute("ALTER TABLE mt5_execution_commands ADD COLUMN owner_strategy TEXT NOT NULL DEFAULT 'QUICK'")
        if "long_account_id" not in columns:
            db.execute("ALTER TABLE mt5_execution_commands ADD COLUMN long_account_id TEXT")
        db.execute("""
            UPDATE mt5_execution_commands
            SET state='EXPIRED', updated_at=?
            WHERE command_type IN ('MODIFY','CLOSE')
              AND state IN ('QUEUED','DELIVERED')
              AND (position_magic IS NULL OR position_comment IS NULL)
        """, (_now().isoformat(),))
        # Commands created before stable POSITION_IDENTIFIER support cannot
        # safely follow a ticket migration. Expire queued work and quarantine
        # delivered work for broker-history reconciliation; never redeliver it.
        migration_time = _now().isoformat()
        db.execute("""
            UPDATE mt5_execution_commands
            SET state=CASE WHEN state='QUEUED' THEN 'EXPIRED' ELSE 'UNKNOWN' END,
                updated_at=?,
                result_json=CASE WHEN state='QUEUED'
                    THEN '{"reason":"Stable MT5 position identifier unavailable after schema migration"}'
                    ELSE '{"reason":"Delivered management command lacks stable MT5 position identifier","reconciliation_required":true}'
                END
            WHERE command_type IN ('MODIFY','CLOSE')
              AND state IN ('QUEUED','DELIVERED')
              AND position_identifier IS NULL
        """, (migration_time,))
        db.execute("""CREATE INDEX IF NOT EXISTS idx_mt5_execution_commands_poll
            ON mt5_execution_commands(profile_id, state, expires_at, created_at)""")


def _size_from_snapshot(
    signal: dict[str, Any], bridge: dict[str, Any], instrument: dict[str, Any],
    risk_percent: float,
) -> dict[str, float]:
    """Size from the executable MT5 quote and verified broker contract metadata."""
    if isinstance(risk_percent, bool) or not isinstance(risk_percent, (int, float)):
        raise ValueError("Execution risk must be a finite number between 0.01% and 0.50%.")
    if not math.isfinite(risk_percent) or not 0.01 <= risk_percent <= MAX_RISK_PERCENT:
        raise ValueError("Execution risk must be between 0.01% and 0.50%.")
    if not isinstance(signal, dict) or not isinstance(bridge, dict) or not isinstance(instrument, dict):
        raise ValueError("Signal, account snapshot and broker instrument metadata are required.")

    symbol = str(signal.get("symbol") or "").upper()
    direction = str(signal.get("direction") or "").upper()
    if symbol not in {"EURUSD", "XAUUSD"} or instrument.get("symbol") != symbol:
        raise ValueError("Sizing instrument does not match the approved EURUSD/XAUUSD signal.")
    if direction not in {"BUY", "SELL"}:
        raise ValueError("A valid BUY or SELL direction is required for risk sizing.")
    if instrument.get("quote_usable") is not True:
        raise ValueError("A fresh usable MT5 quote is required for risk sizing.")

    def positive_number(value: Any, field: str) -> float:
        if isinstance(value, bool):
            raise ValueError(f"Broker {field} must be a finite positive number.")
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError(f"Broker {field} must be a finite positive number.") from error
        if not math.isfinite(number) or number <= 0:
            raise ValueError(f"Broker {field} must be a finite positive number.")
        return number

    equity = positive_number(bridge.get("equity"), "equity")
    free_margin = positive_number(bridge.get("free_margin"), "free margin")
    tick_size = positive_number(instrument.get("trade_tick_size"), "trade tick size")
    tick_value = positive_number(
        instrument.get("trade_tick_value_loss") or instrument.get("trade_tick_value"),
        "loss tick value",
    )
    volume_min = positive_number(instrument.get("volume_min"), "minimum volume")
    volume_max = positive_number(instrument.get("volume_max"), "maximum volume")
    volume_step = positive_number(instrument.get("volume_step"), "volume step")
    margin_per_lot = positive_number(
        instrument.get("margin_per_lot_buy" if direction == "BUY" else "margin_per_lot_sell"),
        "estimated margin per lot",
    )
    signal_entry = positive_number(signal.get("entry_price"), "approved signal entry")
    stop = positive_number(signal.get("stop_loss"), "stop loss")
    bid = positive_number(instrument.get("bid"), "bid quote")
    ask = positive_number(instrument.get("ask"), "ask quote")
    if ask < bid:
        raise ValueError("MT5 ask quote cannot be below bid quote.")
    if volume_max < volume_min:
        raise ValueError("Broker maximum volume cannot be below minimum volume.")

    # A BUY is opened at Ask and a SELL at Bid. Using the strategy's midpoint/
    # planned entry would understate the stop distance and can oversize volume.
    sizing_entry = ask if direction == "BUY" else bid
    if direction == "BUY" and stop >= sizing_entry:
        raise ValueError("BUY stop loss must remain below the executable Ask quote.")
    if direction == "SELL" and stop <= sizing_entry:
        raise ValueError("SELL stop loss must remain above the executable Bid quote.")
    distance = sizing_entry - stop if direction == "BUY" else stop - sizing_entry
    if not math.isfinite(distance) or distance <= 0:
        raise ValueError("A positive executable-quote-to-stop distance is mandatory.")

    risk_cash = equity * float(risk_percent) / 100.0
    loss_per_lot = (distance / tick_size) * tick_value
    if not math.isfinite(loss_per_lot) or loss_per_lot <= 0:
        raise ValueError("Broker tick-value risk calculation is invalid.")
    raw_volume = risk_cash / loss_per_lot
    steps = math.floor((raw_volume + 1e-12) / volume_step)
    volume = round(steps * volume_step, 8)
    if volume < volume_min:
        raise ValueError("Minimum broker volume would exceed the configured risk budget.")
    if volume > volume_max:
        raise ValueError("Risk-sized volume exceeds the broker maximum; command rejected rather than capped.")
    estimated_risk = loss_per_lot * volume
    if not math.isfinite(estimated_risk) or estimated_risk > risk_cash + max(1e-8, risk_cash * 1e-9):
        raise ValueError("Rounded broker volume would exceed the configured stop-risk budget.")
    estimated_margin = margin_per_lot * volume
    if not math.isfinite(estimated_margin) or estimated_margin > free_margin * MAX_MARGIN_FRACTION:
        raise ValueError("Estimated margin exceeds 50% of available free margin.")
    return {
        "volume": volume,
        "risk_cash": risk_cash,
        "estimated_risk": estimated_risk,
        "estimated_margin": estimated_margin,
        "risk_percent": float(risk_percent),
        "sizing_entry_price": sizing_entry,
        "signal_entry_price": signal_entry,
    }


def _create_for_signal(profile_id: str, signal: dict[str, Any], risk_percent: float) -> dict[str, Any]:
    _require_broker_commands_enabled()
    if not BROKER_ORDER_SUBMISSION_ENABLED:
        raise ValueError("Broker order submission is disabled during strategy validation.")
    binding = get_profile_broker(profile_id)
    bridge = get_bridge_status(profile_id)
    if not _execution_terminal(profile_id, binding, bridge):
        raise ValueError("A matching authenticated MT5 terminal and the correct account-mode strategy permission are required.")
    if signal["state"] != "ACKNOWLEDGED":
        raise ValueError("The terminal must acknowledge the approved signal before execution is queued.")
    if signal["broker"] != binding.get("broker") or str(signal["account_id"]) != str(binding.get("account_id")):
        raise ValueError("Signal broker/account no longer matches the selected MT5 account.")
    lifecycle = get_setup_lifecycle(signal["setup_id"])
    if str((lifecycle or {}).get("status") or "").upper() not in {"PENDING", "ACTIVE"}:
        raise ValueError("Setup lifecycle is no longer eligible for execution.")
    instrument = next((x for x in bridge.get("instruments", []) if x.get("symbol") == signal["symbol"]), None)
    if not isinstance(instrument, dict) or instrument.get("quote_usable") is not True:
        raise ValueError("A fresh usable quote is required before MT5 execution.")
    bid, ask = float(instrument["bid"]), float(instrument["ask"])
    if signal["direction"] == "BUY" and bid <= float(signal["stop_loss"]):
        raise ValueError("BUY stop-loss has already been crossed.")
    if signal["direction"] == "SELL" and ask >= float(signal["stop_loss"]):
        raise ValueError("SELL stop-loss has already been crossed.")
    atr = float(json.loads(signal["risk_assessment_json"]).get("atr") or 0)
    midpoint = (bid + ask) / 2
    if atr <= 0 or abs(midpoint - float(signal["entry_price"])) > atr * 0.5:
        raise ValueError("Current quote has moved outside the approved entry-drift limit.")
    target = signal.get("target_1")
    if target is None:
        raise ValueError("A first take-profit target is mandatory for broker execution.")
    target = float(target)
    if (signal["direction"] == "BUY" and target <= ask) or (signal["direction"] == "SELL" and target >= bid):
        raise ValueError("First take-profit target is no longer on the correct side of market.")
    sizing = _size_from_snapshot(signal, bridge, instrument, risk_percent)
    history = get_bridge_deal_history(profile_id, limit=10_000)
    session_id = None
    session_magic = None
    session_comment = None
    with get_connection() as db:
        ownership_table = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='quick_session_execution_ownership'"
        ).fetchone()
        if ownership_table:
            owner = db.execute("""
                SELECT o.session_id, o.magic_number, o.comment_tag, q.status
                FROM quick_session_execution_ownership o
                JOIN quick_trading_sessions q ON q.id=o.session_id
                WHERE o.profile_id=? AND o.broker=? AND o.broker_account_id=?
                  AND o.server_name=? AND q.status IN ('RUNNING','CLOSING')
                  AND q.execution_mode='BROKER_EXECUTION'
                ORDER BY q.started_at DESC LIMIT 1
            """, (profile_id, binding["broker"], str(binding["account_id"]),
                  str(bridge["server"]))).fetchone()
            if owner is not None:
                if owner["status"] != "RUNNING":
                    raise ValueError("Quick Trading is closing; no new entries are allowed.")
                session_id = str(owner["session_id"])
                session_magic = int(owner["magic_number"])
                session_comment = str(owner["comment_tag"])
    if bridge.get("account_trade_mode") == "REAL" and session_magic is None:
        raise ValueError("Live entries are permitted only inside an active, ownership-bound Quick Trading session.")
    now = _now().isoformat()
    command_id = uuid.uuid4().hex
    with get_connection() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT * FROM mt5_execution_commands WHERE profile_id=? AND signal_id=?",
            (profile_id, signal["signal_id"]),
        ).fetchone()
        if existing:
            return dict(existing)
        account_risk = evaluate_account_wide_risk(
            profile_id, bridge, history,
            candidate_risk_cash=sizing["risk_cash"], connection=db,
        )
        if account_risk.get("new_positions_allowed") is not True:
            raise ValueError(
                "Account-wide aggregate risk limit guard is holding this entry: "
                + ", ".join(account_risk.get("blockers", []))
            )
        db.execute("""
            INSERT OR IGNORE INTO mt5_execution_commands (
                command_id, profile_id, signal_id, broker, account_id, server_name,
                quick_session_id, position_magic, position_comment,
                symbol, direction, volume, entry_price, max_entry_deviation, stop_loss, take_profit,
                risk_percent, risk_cash, estimated_margin, state, expires_at,
                created_at, updated_at            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            command_id, profile_id, signal["signal_id"], binding["broker"],
            str(binding["account_id"]), str(bridge["server"]), session_id, session_magic, session_comment,
            signal["symbol"], signal["direction"], sizing["volume"], signal["entry_price"], atr * 0.5,
            signal["stop_loss"], target, sizing["risk_percent"], sizing["risk_cash"],
            sizing["estimated_margin"], "QUEUED", signal["expires_at"], now, now,
        ))
        row = db.execute(
            "SELECT * FROM mt5_execution_commands WHERE profile_id=? AND signal_id=?",
            (profile_id, signal["signal_id"]),
        ).fetchone()
    return dict(row)


def ensure_no_unowned_pending_open_commands(profile_id: str, account_id: str) -> None:
    """Do not start a broker Quick session while unowned generic entries are unresolved."""
    with get_connection() as db:
        table = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mt5_execution_commands'"
        ).fetchone()
        if table is None:
            return
        pending = db.execute("""
            SELECT COUNT(*) AS count FROM mt5_execution_commands
            WHERE profile_id=? AND account_id=? AND command_type='OPEN'
              AND quick_session_id IS NULL
              AND state IN ('QUEUED','DELIVERED','UNKNOWN')
        """, (profile_id, str(account_id))).fetchone()
    if int(pending["count"] or 0) > 0:
        raise ValueError(
            "Resolve pending unowned MT5 entry commands before starting a broker Quick session."
        )


def queue_quick_session_entry(profile_id: str, session_id: str, signal_id: str) -> dict[str, Any]:
    """Queue a session-owned Quick entry on a verified DEMO or explicitly armed REAL account."""
    _require_broker_commands_enabled()
    if not BROKER_ORDER_SUBMISSION_ENABLED or not QUICK_ENTRY_SUBMISSION_ENABLED:
        raise ValueError("Quick broker order submission is disabled during strategy validation.")
    from app.services.quick_session_ownership import (
        get_quick_session_ownership, identify_session_positions, reconcile_quick_session_pnl,
    )
    from app.services.quick_trading import get_quick_session

    if not isinstance(signal_id, str) or not signal_id.strip() or len(signal_id) > 64:
        raise ValueError("A valid approved signal ID is required.")
    session = get_quick_session(session_id)
    if not session or session.get("status") != "RUNNING":
        raise ValueError("Quick Trading session is not RUNNING; no new entries are allowed.")
    if session.get("execution_mode") != "BROKER_EXECUTION":
        raise ValueError("Broker Quick entries require a broker-bound Quick session.")
    ownership = get_quick_session_ownership(session_id)
    if not ownership or ownership.get("profile_id") != profile_id:
        raise ValueError("Quick session is not bound to this broker profile.")
    binding = get_profile_broker(profile_id)
    bridge = get_bridge_status(profile_id)
    if not _execution_terminal(profile_id, binding, bridge):
        raise ValueError("Quick entries require a matching authenticated MT5 terminal and the correct account-mode permission.")
    if (
        bridge.get("broker") != ownership["broker"]
        or str(bridge.get("account_id") or "") != ownership["broker_account_id"]
        or str(bridge.get("server") or "").casefold() != ownership["server_name"].casefold()
    ):
        raise ValueError("Quick session broker identity no longer matches the connected MT5 account.")

    reconciliation = reconcile_quick_session_pnl(session_id)
    if reconciliation["session"].get("status") != "RUNNING":
        raise ValueError("Quick Trading target or deadline has been reached; new entries are stopped.")
    positions = identify_session_positions(session_id, bridge)["owned_positions"]
    with get_connection() as db:
        signal_row = db.execute(
            "SELECT * FROM live_bridge_signals WHERE profile_id=? AND signal_id=?",
            (profile_id, signal_id),
        ).fetchone()
    if signal_row is None:
        raise ValueError("Approved MT5 signal was not found for this profile.")
    signal = dict(signal_row)
    if signal.get("owner_strategy") != "QUICK":
        raise ValueError("Quick Trading requires an explicitly Quick-owned opportunity; unowned or Long-owned signals are not executable.")
    if signal.get("state") != "ACKNOWLEDGED":
        raise ValueError("The MT5 terminal must acknowledge this approved signal before Quick execution.")
    if signal.get("broker") != ownership["broker"] or str(signal.get("account_id")) != ownership["broker_account_id"]:
        raise ValueError("Signal broker/account does not match the Quick session.")
    # Quick is a position-basket strategy: multiple independently sized positions
    # may coexist on XAUUSD. Session ownership, pending-command idempotency and
    # aggregate account risk remain the controlling constraints.
    # QUICK opportunities have their own lifecycle; Research setup lifecycle
    # is exclusively a LONG Trading concern. Signal state/expiry and broker
    # acknowledgement below remain mandatory for both execution safety and delivery.
    instrument = next((item for item in bridge.get("instruments", []) if item.get("symbol") == signal["symbol"]), None)
    if not isinstance(instrument, dict) or instrument.get("quote_usable") is not True:
        raise ValueError("A fresh usable quote is required for a Quick entry.")
    bid, ask = float(instrument["bid"]), float(instrument["ask"])
    atr = float(json.loads(signal["risk_assessment_json"]).get("atr") or 0)
    midpoint = (bid + ask) / 2
    if atr <= 0 or abs(midpoint-float(signal["entry_price"])) > atr*0.5:
        raise ValueError("Quick entry quote moved outside the approved 0.5 ATR drift limit.")
    target = signal.get("target_1")
    if target is None:
        raise ValueError("Quick entry requires an approved first take-profit.")
    target = float(target)
    if (signal["direction"] == "BUY" and (bid <= float(signal["stop_loss"]) or target <= ask)) or (
        signal["direction"] == "SELL" and (ask >= float(signal["stop_loss"]) or target >= bid)
    ):
        raise ValueError("Quick entry stop or target geometry is no longer valid.")
    sizing = _size_from_snapshot(
        signal, bridge, instrument, _execution_risk_percent(profile_id, bridge)
    )
    history = get_bridge_deal_history(profile_id, limit=10_000)
    now = _now()
    signal_expiry = datetime.fromisoformat(str(signal["expires_at"]).replace("Z","+00:00"))
    session_deadline = datetime.fromisoformat(str(session["deadline_at"]).replace("Z","+00:00"))
    expires = min(signal_expiry, session_deadline, now + timedelta(minutes=2))
    if signal_expiry.tzinfo is None or session_deadline.tzinfo is None or expires <= now:
        raise ValueError("Quick entry signal or session has expired.")
    command_id = uuid.uuid4().hex
    with get_connection() as db:
        # Serialize the per-session position cap, per-symbol pending check,
        # idempotency lookup and insert so concurrent scans cannot race into
        # two entries for the same instrument.
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT * FROM mt5_execution_commands WHERE profile_id=? AND signal_id=?",
            (profile_id, signal_id),
        ).fetchone()
        if existing:
            if existing["quick_session_id"] != session_id:
                raise ValueError("This signal is already assigned to another execution workflow.")
            return dict(existing)

        pending_position_exit = db.execute("""
            SELECT command_id, state FROM mt5_execution_commands
            WHERE profile_id=? AND broker=? AND account_id=? AND lower(server_name)=lower(?)
              AND command_type='CLOSE' AND owner_strategy='QUICK'
              AND position_magic=?
              AND substr(position_comment,1,?)=?
              AND (
                    state IN ('DELIVERED','UNKNOWN')
                    OR (state='QUEUED' AND expires_at>?)
              )
            ORDER BY created_at DESC LIMIT 1
        """, (
            profile_id, ownership["broker"], ownership["broker_account_id"],
            ownership["server_name"], int(ownership["magic_number"]),
            len(str(ownership["comment_tag"])) + 1,
            str(ownership["comment_tag"]) + ":", now.isoformat(),
        )).fetchone()
        if pending_position_exit is not None:
            raise ValueError(
                "A Quick position CLOSE command is pending broker acknowledgement; "
                "new entries are blocked until the position exit is reconciled."
            )

        account_risk = evaluate_account_wide_risk(
            profile_id, bridge, history,
            candidate_risk_cash=sizing["risk_cash"], connection=db,
        )
        if account_risk.get("new_positions_allowed") is not True:
            raise ValueError(
                "Account-wide aggregate risk limit guard is holding this Quick entry: "
                + ", ".join(account_risk.get("blockers", []))
            )

        pending = db.execute("""
            SELECT COUNT(*) AS count FROM mt5_execution_commands
            WHERE profile_id=? AND quick_session_id=? AND command_type='OPEN'
              AND state IN ('QUEUED','DELIVERED','UNKNOWN') AND expires_at>?
        """, (profile_id, session_id, now.isoformat())).fetchone()
        pending_count = int(pending["count"] or 0)
        if len(positions) + pending_count >= MAX_QUICK_POSITIONS_PER_SESSION:
            raise ValueError(
                "Quick Trading has reached its configured ten-position concurrency limit, including pending entries."
            )

        outstanding = db.execute("""
            SELECT command_id, state, signal_id FROM mt5_execution_commands
            WHERE profile_id=? AND quick_session_id=? AND command_type='OPEN'
              AND symbol=? AND signal_id<>?
              AND (
                    state IN ('DELIVERED','UNKNOWN')
                    OR (state='QUEUED' AND expires_at>?)
              )
            ORDER BY created_at DESC LIMIT 1
        """, (profile_id, session_id, signal["symbol"], signal_id, now.isoformat())).fetchone()
        if outstanding:
            raise ValueError("A Quick entry for this instrument is already pending broker confirmation.")

        db.execute("""
            INSERT INTO mt5_execution_commands (
                command_id,profile_id,signal_id,broker,account_id,server_name,
                command_type,quick_session_id,position_magic,position_comment,
                symbol,direction,volume,entry_price,max_entry_deviation,stop_loss,take_profit,
                risk_percent,risk_cash,estimated_margin,state,expires_at,created_at,updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            command_id,profile_id,signal_id,ownership["broker"],ownership["broker_account_id"],
            ownership["server_name"],"OPEN",session_id,ownership["magic_number"],
            ownership["comment_tag"] + ":" + command_id[:12],
            signal["symbol"],signal["direction"],sizing["volume"],
            signal["entry_price"],atr*0.5,signal["stop_loss"],target,sizing["risk_percent"],
            sizing["risk_cash"],sizing["estimated_margin"],"QUEUED",expires.isoformat(),
            now.isoformat(),now.isoformat(),
        ))
        row = db.execute("SELECT * FROM mt5_execution_commands WHERE command_id=?",(command_id,)).fetchone()
    return dict(row)


def _has_active_broker_quick_session(profile_id: str) -> bool:
    """Block generic orders as soon as a broker Quick session is created, even before ownership bind completes."""
    prefix = f"broker:{profile_id}:"
    with get_connection() as db:
        table = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='quick_trading_sessions'"
        ).fetchone()
        if table is None:
            return False
        row = db.execute("""
            SELECT 1 FROM quick_trading_sessions
            WHERE substr(account_id,1,?)=? AND execution_mode='BROKER_EXECUTION'
              AND status IN ('RUNNING','CLOSING')
            LIMIT 1
        """, (len(prefix), prefix)).fetchone()
    return row is not None


def poll_demo_execution_commands(profile_id: str, *, terminal_id: str, limit: int = 1) -> dict[str, Any]:
    if not isinstance(terminal_id, str) or not terminal_id.strip() or len(terminal_id) > 128:
        raise ValueError("A stable terminal instance ID is required for command delivery.")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 5:
        raise ValueError("Execution command poll limit must be between 1 and 5.")
    if not BROKER_COMMANDS_ENABLED:
        return {
            "status": "blocked",
            "commands": [],
            "count": 0,
            "order_submission_enabled": False,
            "position_management_enabled": False,
            "execution_blocker": "BROKER_COMMANDS_DISABLED_DURING_VALIDATION",
        }
    if not isinstance(terminal_id, str) or not terminal_id.strip() or len(terminal_id) > 128:
        raise ValueError("A stable terminal instance ID is required for command delivery.")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 5:
        raise ValueError("Execution command poll limit must be between 1 and 5.")
    binding = get_profile_broker(profile_id)
    bridge = get_bridge_status(profile_id)
    if not _position_management_terminal(profile_id, binding, bridge):
        raise ValueError("A matching authenticated DEMO or REAL MT5 terminal is required for command polling.")
    live_armed = (
        bridge.get("account_trade_mode") == "REAL"
        and read_live_quick_execution_permission(profile_id).get("armed") is True
    )
    is_live = bridge.get("account_trade_mode") == "REAL"
    try:
        from app.services.long_trading_ownership import (
            read_live_long_execution_permission, read_long_trading_activation,
        )
        long_runtime_enabled = read_long_trading_activation(profile_id).get("enabled") is True
        live_long_armed = is_live and long_runtime_enabled and read_live_long_execution_permission(profile_id).get("armed") is True
    except (ImportError, ValueError):
        long_runtime_enabled = False
        live_long_armed = False
    active_quick_session = _has_active_broker_quick_session(profile_id)
    demo_entry_authorized = _execution_terminal(profile_id, binding, bridge)
    try:
        from app.live.protective_stops import audit_protective_stops
        protective_stop_audit = audit_protective_stops(
            profile_id, bridge=bridge, binding=binding,
            repair_owned_positions=True,
        )
    except Exception as stop_error:
        protective_stop_audit = {
            "status": "blocked", "complete": False,
            "blockers": ["PROTECTIVE_STOP_AUDIT_UNAVAILABLE"],
            "reason": str(stop_error)[:240],
            "repair_queued_count": 0, "findings": [],
        }
    protective_stops_clear = protective_stop_audit.get("status") == "clear"
    now = _now().isoformat()
    with get_connection() as db:
        # Queued commands never reached MT5 and may safely expire. A delivered
        # command may already have executed; quarantine it for broker evidence.
        db.execute("""
            UPDATE mt5_execution_commands SET state='EXPIRED', updated_at=?,
                result_json='{"reason":"Command expired before broker delivery"}'
            WHERE profile_id=? AND state='QUEUED' AND expires_at<=?
        """, (now, profile_id, now))
        db.execute("""
            UPDATE mt5_execution_commands SET state='UNKNOWN', updated_at=?,
                result_json='{"reason":"Broker acknowledgement timed out after delivery","reconciliation_required":true}'
            WHERE profile_id=? AND state='DELIVERED' AND expires_at<=?
        """, (now, profile_id, now))
        signal_table = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='live_bridge_signals'"
        ).fetchone()
        if signal_table:
            signal_columns = {row["name"] for row in db.execute("PRAGMA table_info(live_bridge_signals)").fetchall()}
            if "owner_strategy" not in signal_columns:
                db.execute("ALTER TABLE live_bridge_signals ADD COLUMN owner_strategy TEXT NOT NULL DEFAULT 'QUICK'")
        eligible = db.execute("""
            SELECT s.* FROM live_bridge_signals s
            LEFT JOIN mt5_execution_commands c
              ON c.profile_id=s.profile_id AND c.signal_id=s.signal_id
            WHERE s.profile_id=? AND s.state='ACKNOWLEDGED' AND s.owner_strategy='QUICK' AND s.expires_at>?
              AND c.command_id IS NULL
            ORDER BY s.created_at ASC LIMIT ?
        """, (profile_id, now, limit)).fetchall()
    created = []
    if not is_live and demo_entry_authorized and not active_quick_session and protective_stops_clear:
        for signal_row in eligible:
            try:
                if assess_market_entry_readiness(str(signal_row["symbol"]), bridge, direction=signal_row["direction"]).get("ready") is not True:
                    continue
                created.append(_create_for_signal(profile_id, dict(signal_row), _execution_risk_percent(profile_id, bridge)))
            except ValueError:
                # A rejected candidate is not a command; signal remains auditable.
                continue
    try:
        delivery_history = get_bridge_deal_history(profile_id, limit=10_000)
        delivery_risk = evaluate_account_wide_risk(
            profile_id, bridge, delivery_history,
        )
        open_delivery_allowed = (
            BROKER_ORDER_SUBMISSION_ENABLED
            and delivery_risk.get("new_positions_allowed") is True
            and protective_stops_clear
        )
    except Exception as risk_error:
        delivery_risk = {
            "status": "blocked",
            "new_positions_allowed": False,
            "blockers": ["ACCOUNT_WIDE_RISK_EVIDENCE_UNAVAILABLE"],
            "reason": str(risk_error)[:240],
        }
        open_delivery_allowed = False
    if not protective_stops_clear:
        open_delivery_allowed = False

    with get_connection() as db:
        quick_table = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='quick_trading_sessions'"
        ).fetchone()
        query = """
            SELECT * FROM mt5_execution_commands
            WHERE profile_id=? AND broker=? AND account_id=?
              AND lower(server_name)=lower(?)
              AND state IN ('QUEUED','DELIVERED') AND expires_at>?
              AND (terminal_id IS NULL OR terminal_id=?)
              AND (
                    (?=1 AND owner_strategy='QUICK')
                    OR (?=1 AND owner_strategy='LONG')
                    OR (?=1 AND command_type IN ('MODIFY','CLOSE'))
                    OR (?=1 AND command_type IN ('MODIFY','CLOSE'))
                    OR (?=1 AND command_type='OPEN' AND owner_strategy='QUICK' AND quick_session_id IS NOT NULL)
                    OR (?=1 AND command_type='OPEN' AND owner_strategy='LONG' AND long_account_id IS NOT NULL)
                  )
        """
        if quick_table:
            query += """
              AND (
                    command_type!='OPEN' OR quick_session_id IS NULL
                    OR EXISTS (
                        SELECT 1 FROM quick_trading_sessions q
                        WHERE q.id=mt5_execution_commands.quick_session_id
                          AND q.execution_mode='BROKER_EXECUTION'
                          AND q.status='RUNNING'
                    )
                  )
            """
        else:
            # Session-bound OPEN commands cannot be verified without the
            # Quick session ledger; continue allowing non-OPEN management.
            query += " AND (command_type!='OPEN' OR quick_session_id IS NULL) "
        query += """
            ORDER BY CASE WHEN command_type='OPEN' THEN 1 ELSE 0 END ASC,
                     created_at ASC LIMIT ?
        """
        rows = db.execute(
            query, (profile_id, binding["broker"], str(binding["account_id"]),
                    str(bridge["server"]), now, terminal_id, int(not is_live),
                    int(not is_live and long_runtime_enabled), int(not is_live), int(is_live),
                    int(is_live and live_armed), int(live_long_armed), limit)
        ).fetchall()

    # Readiness assessment touches market/recovery stores. Do it outside the
    # command-table read transaction, then lease each approved command atomically.
    commands = []
    for row in rows:
        item = dict(row)
        if item.get("command_type") == "OPEN":
            strategy_authorized = (
                demo_entry_authorized
                if not is_live
                else (
                    live_armed if item.get("owner_strategy") == "QUICK"
                    else live_long_armed
                )
            )
            if not open_delivery_allowed or not strategy_authorized:
                continue
            try:
                if assess_market_entry_readiness(str(item.get("symbol") or ""), bridge, direction=item.get("direction")).get("ready") is not True:
                    continue
            except (ValueError, RuntimeError):
                continue
        with get_connection() as update_db:
            updated = update_db.execute("""
                UPDATE mt5_execution_commands
                SET state='DELIVERED', terminal_id=COALESCE(terminal_id, ?),
                    delivery_count=delivery_count+1, updated_at=?
                WHERE command_id=? AND profile_id=? AND broker=? AND account_id=?
                  AND lower(server_name)=lower(?)
                  AND state IN ('QUEUED','DELIVERED') AND expires_at>?
                  AND (terminal_id IS NULL OR terminal_id=?)
            """, (terminal_id, now, item["command_id"], profile_id, binding["broker"],
                  str(binding["account_id"]), str(bridge["server"]), now, terminal_id)).rowcount
        if updated:
            item["state"] = "DELIVERED"
            item["delivery_count"] += 1
            commands.append({
                "command_id": item["command_id"],
                "command_type": item["command_type"],
                "position_ticket": item["position_ticket"],
                "position_identifier": item.get("position_identifier"),
                "close_volume": item["close_volume"],
                "position_magic": item["position_magic"],
                "position_comment": item["position_comment"],
                "quick_session_id": item["quick_session_id"],
                "owner_strategy": item.get("owner_strategy") or "QUICK",
                "long_account_id": item.get("long_account_id"),
                "signal_id": item["signal_id"],
                "broker": item["broker"],
                "account_id": item["account_id"],
                "server_name": item["server_name"],
                "symbol": item["symbol"],
                "direction": item["direction"],
                "volume": item["volume"],
                "entry_price": item["entry_price"],
                "max_entry_deviation": item["max_entry_deviation"],
                "stop_loss": item["stop_loss"],
                "take_profit": item["take_profit"],
                "risk_percent": item["risk_percent"],
                "risk_cash": item["risk_cash"],
                "expires_at": item["expires_at"],
            })
    return {
        "status": "success",
        "account_trade_mode": bridge.get("account_trade_mode", "UNKNOWN"),
        "commands": commands,
        "count": len(commands),
        "account_wide_risk": delivery_risk,
        "protective_stop_audit": protective_stop_audit,
        "open_entry_delivery_blocked": not (
            BROKER_ORDER_SUBMISSION_ENABLED and open_delivery_allowed
            and (demo_entry_authorized or (is_live and (live_armed or live_long_armed)))
        ),
        "position_management_enabled": True,
        "order_submission_enabled": (
            BROKER_ORDER_SUBMISSION_ENABLED
            and (demo_entry_authorized or (is_live and (live_armed or live_long_armed)))
        ),
        "demo_order_submission_enabled": BROKER_ORDER_SUBMISSION_ENABLED and demo_entry_authorized,
        "demo_entry_armed": demo_entry_authorized,
        "live_quick_order_submission_enabled": BROKER_ORDER_SUBMISSION_ENABLED and QUICK_ENTRY_SUBMISSION_ENABLED and is_live and live_armed,
        "live_long_order_submission_enabled": BROKER_ORDER_SUBMISSION_ENABLED and is_live and live_long_armed,
        "live_order_submission_enabled": BROKER_ORDER_SUBMISSION_ENABLED and is_live and (live_armed or live_long_armed),
    }


def acknowledge_demo_execution_command(
    profile_id: str, command_id: str, *, terminal_id: str, outcome: str,
    terminal_ticket: str = "", fill_price: float | None = None,
    filled_volume: float | None = None, retcode: int | None = None,
    reason: str = "",
) -> dict[str, Any]:
    allowed = {"REJECTED", "UNKNOWN", "EXECUTED"}
    if not isinstance(terminal_id, str) or not terminal_id.strip() or len(terminal_id) > 128:
        raise ValueError("A stable terminal instance ID is required for execution acknowledgement.")
    if outcome not in allowed:
        raise ValueError("Unsupported execution command outcome.")
    if len(reason) > 240 or len(terminal_ticket) > 32:
        raise ValueError("Execution acknowledgement field is too long.")
    for name, value in (("fill_price", fill_price), ("filled_volume", filled_volume)):
        if value is not None and (not math.isfinite(float(value)) or float(value) <= 0):
            raise ValueError(f"{name} must be finite and positive.")
    now = _now().isoformat()
    binding = get_profile_broker(profile_id)
    bridge = get_bridge_status(profile_id)
    with get_connection() as db:
        row = db.execute(
            "SELECT * FROM mt5_execution_commands WHERE profile_id=? AND command_id=?",
            (profile_id, command_id),
        ).fetchone()
        if row is None:
            raise ValueError("Execution command does not exist for this profile.")
        # New-entry permissions control command creation and delivery. They
        # must not prevent the exact terminal from reporting the outcome of a
        # command already delivered before a runtime/Live disarm.
        late_result = (
            row["state"] in {"DELIVERED", "UNKNOWN"}
            and bool(row["terminal_id"])
            and row["terminal_id"] == terminal_id
        )
        if late_result:
            allowed_terminal = _position_management_terminal(profile_id, binding, bridge)
        elif row["owner_strategy"] == "LONG" or row["command_type"] in {"MODIFY", "CLOSE"}:
            allowed_terminal = _position_management_terminal(profile_id, binding, bridge)
        else:
            allowed_terminal = _execution_terminal(profile_id, binding, bridge)
        if not allowed_terminal:
            raise ValueError("The matching terminal is not authorized for this command type.")
        if row["broker"] != binding["broker"] or str(row["account_id"]) != str(binding["account_id"]):
            raise ValueError("Execution command belongs to a different account.")
        expected_server = str(binding.get("server_name") or "").strip()
        command_server = str(row["server_name"] or "").strip()
        if not expected_server or not command_server or command_server.casefold() != expected_server.casefold():
            raise ValueError("Execution command belongs to a different broker server.")
        if row["terminal_id"] != terminal_id:
            raise ValueError("Execution command is leased to a different MT5 terminal instance.")
        if row["state"] in {"EXECUTED", "REJECTED", "EXPIRED"}:
            if row["state"] == outcome:
                return {"command_id": command_id, "state": row["state"], "idempotent": True}
            raise ValueError("Execution command is already in a terminal state.")
        if row["state"] == "UNKNOWN":
            if outcome == "UNKNOWN":
                return {"command_id": command_id, "state": "UNKNOWN", "idempotent": True}
            if not late_result:
                raise ValueError("Unknown command can only be resolved by its originally leased terminal.")
        elif row["state"] != "DELIVERED":
            raise ValueError("Execution command must be delivered before acknowledgement.")
        if outcome == "EXECUTED" and (not terminal_ticket or fill_price is None or filled_volume is None):
            raise ValueError("Executed acknowledgement requires broker ticket, fill price and filled volume.")
        effective_outcome = outcome
        if outcome == "EXECUTED" and row["command_type"] in {"OPEN", "CLOSE"}:
            required_volume = float(
                row["close_volume"] if row["command_type"] == "CLOSE" else row["volume"]
            )
            if float(filled_volume) + 1e-8 < required_volume:
                effective_outcome = "UNKNOWN"
                reason = (reason + "; " if reason else "") + "Partial fill; broker reconciliation required."
        db.execute("""
            UPDATE mt5_execution_commands
            SET state=?, terminal_ticket=?, fill_price=?, filled_volume=?,
                retcode=?, result_json=?, updated_at=?
            WHERE command_id=? AND profile_id=? AND state IN ('DELIVERED','UNKNOWN')
        """, (
            effective_outcome, terminal_ticket or None, fill_price, filled_volume, retcode,
            json.dumps({"reason": reason, "outcome": effective_outcome,
                        "reported_outcome": outcome}, sort_keys=True),
            now, command_id, profile_id,
        ))
    return {"command_id": command_id, "state": effective_outcome, "idempotent": False}


def reconcile_demo_execution_commands(
    profile_id: str, *, broker: str, account_id: str, server_name: str,
    positions: list[dict[str, Any]], deals: list[dict[str, Any]],
) -> dict[str, int]:
    """Resolve uncertain/late command acknowledgements from broker-side evidence."""
    server = str(server_name or "").casefold()
    binding = get_profile_broker(profile_id)
    expected_server = str(binding.get("server_name") or "").strip()
    if (broker != binding.get("broker") or
        str(account_id) != str(binding.get("account_id") or "") or
        (expected_server and expected_server.casefold() != str(server_name).casefold())):
        return {"matched": 0, "updated": 0}
    bridge = get_bridge_status(profile_id)
    if bridge.get("account_trade_mode") not in {"DEMO", "REAL"}:
        return {"matched": 0, "updated": 0}

    evidence: dict[str, dict[str, Any]] = {}
    for deal in deals:
        comment = str(deal.get("comment") or "")
        if not comment.startswith("KITT:"):
            continue
        short_id = comment[5:21]
        if len(short_id) != 16 or deal.get("entry") not in {"IN", "INOUT"}:
            continue
        evidence[short_id] = {
            "ticket": str(deal.get("ticket") or ""),
            "price": deal.get("price"),
            "volume": deal.get("volume"),
            "source": "DEAL_HISTORY",
        }
    for position in positions:
        comment = str(position.get("comment") or "")
        if not comment.startswith("KITT:"):
            continue
        short_id = comment[5:21]
        if len(short_id) != 16 or short_id in evidence:
            continue
        evidence[short_id] = {
            "ticket": str(position.get("ticket") or ""),
            "price": position.get("price_open"),
            "volume": position.get("volume"),
            "source": "OPEN_POSITION",
        }

    management_deals: dict[str, dict[str, Any]] = {}
    for deal in deals:
        comment = str(deal.get("comment") or "")
        if ":" not in comment or deal.get("entry") not in {"OUT", "OUT_BY", "INOUT"}:
            continue
        command_suffix = comment.rsplit(":", 1)[-1]
        if len(command_suffix) != 12:
            continue
        try:
            deal_price = float(deal.get("price"))
            deal_volume = float(deal.get("volume"))
            if not math.isfinite(deal_price) or deal_price <= 0 or not math.isfinite(deal_volume) or deal_volume <= 0:
                continue
        except (TypeError, ValueError, OverflowError):
            continue
        position_id = str(deal.get("position_id") or deal.get("position_ticket") or "")
        deal_ticket = str(deal.get("ticket") or "")
        if not position_id or not deal_ticket:
            continue
        existing_deal = management_deals.get(command_suffix)
        if existing_deal is not None:
            # A repeated deal-history row must never inflate confirmed close
            # volume. Duplicate ticket evidence makes this command ambiguous.
            if deal_ticket in existing_deal["deal_tickets"]:
                existing_deal["position_id"] = None
                continue
            existing_deal["deal_tickets"].add(deal_ticket)
            if existing_deal.get("magic") != deal.get("magic"):
                continue
            if existing_deal.get("position_id") != position_id:
                # A reused/copied command suffix across different positions is
                # ambiguous evidence; never aggregate it into one close result.
                existing_deal["position_id"] = None
                continue
            if existing_deal.get("position_id") is None:
                continue
            prior_volume = float(existing_deal["volume"])
            total_volume = prior_volume + deal_volume
            existing_deal["price"] = (
                float(existing_deal["price"]) * prior_volume + deal_price * deal_volume
            ) / total_volume
            existing_deal["volume"] = total_volume
            existing_deal["ticket"] = str(deal.get("ticket") or existing_deal["ticket"])
        else:
            management_deals[command_suffix] = {
                "ticket": deal_ticket,
                "deal_tickets": {deal_ticket},
                "position_id": position_id,
                "price": deal_price,
                "volume": deal_volume,
                "magic": deal.get("magic"),
                "comment": comment,
            }
    positions_by_ticket = {str(p.get("ticket")): p for p in positions}
    matched = updated = 0
    now = _now().isoformat()
    with get_connection() as db:
        rows = db.execute("""
            SELECT * FROM mt5_execution_commands
            WHERE profile_id=? AND broker=? AND account_id=?
              AND lower(server_name)=lower(?)
              AND state IN ('QUEUED','DELIVERED','UNKNOWN')
        """, (profile_id, broker, str(account_id), str(server_name))).fetchall()
        for row in rows:
            if row["command_type"] == "MODIFY":
                position = next((
                    p for p in positions
                    if str(p.get("position_id") or p.get("ticket") or "") == str(row["position_identifier"] or row["position_ticket"] or "")
                ), None)
                if position is None:
                    continue
                # A matching ticket and stop/target values are not sufficient:
                # require the exact immutable strategy ownership tags before
                # resolving an uncertain protective modification.
                if (
                    row["position_magic"] is None
                    or not row["position_comment"]
                    or position.get("magic") != row["position_magic"]
                    or str(position.get("comment") or "") != str(row["position_comment"])
                ):
                    continue
                try:
                    actual_sl = float(position.get("stop_loss") or 0)
                    actual_tp = float(position.get("take_profit") or 0)
                    target_sl = float(row["stop_loss"])
                    target_tp = float(row["take_profit"])
                    price = float(position.get("price_current") or 0)
                    volume = float(position.get("volume") or 0)
                    if (abs(actual_sl-target_sl)>1e-8 or abs(actual_tp-target_tp)>1e-8 or
                        not math.isfinite(price) or price<=0 or not math.isfinite(volume) or volume<=0):
                        continue
                except (TypeError, ValueError, OverflowError):
                    continue
                changed = db.execute("""
                    UPDATE mt5_execution_commands
                    SET state='EXECUTED', terminal_ticket=?, fill_price=?,
                        filled_volume=?, result_json=?, updated_at=?
                    WHERE command_id=? AND profile_id=?
                      AND state IN ('QUEUED','DELIVERED','UNKNOWN')
                """, (str(position.get("ticket") or row["position_ticket"]), price, volume,
                      json.dumps({"source":"POSITION_STATE_RECONCILIATION"},sort_keys=True),
                      now,row["command_id"],profile_id)).rowcount
                matched += 1
                updated += int(bool(changed))
                continue
            if row["command_type"] == "CLOSE":
                item = management_deals.get(str(row["command_id"])[:12])
            elif row["position_magic"] is not None and row["position_comment"]:
                owner_tag = str(row["position_comment"])
                matching_deals: list[dict[str, Any]] = []
                seen_deal_tickets: set[str] = set()
                ambiguous_deal_history = False
                for deal in deals:
                    comment = str(deal.get("comment") or "")
                    if not (
                        deal.get("magic") == row["position_magic"]
                        and (comment == owner_tag or comment.startswith(owner_tag + ":"))
                        and deal.get("entry") in {"IN", "INOUT"}
                    ):
                        continue
                    deal_ticket = str(deal.get("ticket") or "")
                    if not deal_ticket or deal_ticket in seen_deal_tickets:
                        ambiguous_deal_history = True
                        continue
                    seen_deal_tickets.add(deal_ticket)
                    try:
                        price_value = float(deal.get("price"))
                        volume_value = float(deal.get("volume"))
                        if math.isfinite(price_value) and price_value > 0 and math.isfinite(volume_value) and volume_value > 0:
                            matching_deals.append({
                                "ticket": deal_ticket,
                                "price": price_value, "volume": volume_value,
                            })
                        else:
                            ambiguous_deal_history = True
                    except (TypeError, ValueError, OverflowError):
                        ambiguous_deal_history = True
                item = None
                if matching_deals and not ambiguous_deal_history:
                    total_volume = sum(float(value["volume"]) for value in matching_deals)
                    weighted_price = sum(
                        float(value["price"]) * float(value["volume"]) for value in matching_deals
                    ) / total_volume
                    item = {
                        "ticket": ",".join(dict.fromkeys(value["ticket"] for value in matching_deals if value["ticket"])),
                        "price": weighted_price, "volume": total_volume,
                        "source": "SESSION_OWNED_DEAL",
                    }
                if item is None:
                    matching_positions = []
                    for position in positions:
                        comment = str(position.get("comment") or "")
                        if not (
                            position.get("magic") == row["position_magic"]
                            and (comment == owner_tag or comment.startswith(owner_tag + ":"))
                        ):
                            continue
                        try:
                            price_value = float(position.get("price_open"))
                            volume_value = float(position.get("volume"))
                            if math.isfinite(price_value) and price_value > 0 and math.isfinite(volume_value) and volume_value > 0:
                                matching_positions.append({
                                    "ticket": str(position.get("ticket") or ""),
                                    "price": price_value, "volume": volume_value,
                                })
                        except (TypeError, ValueError, OverflowError):
                            continue
                    if matching_positions:
                        total_volume = sum(float(value["volume"]) for value in matching_positions)
                        weighted_price = sum(
                            float(value["price"]) * float(value["volume"]) for value in matching_positions
                        ) / total_volume
                        item = {
                            "ticket": ",".join(dict.fromkeys(value["ticket"] for value in matching_positions if value["ticket"])),
                            "price": weighted_price, "volume": total_volume,
                            "source": "SESSION_OWNED_POSITION",
                        }
            else:
                item = evidence.get(str(row["command_id"])[:16])
            if item is None:
                continue
            if row["command_type"] == "OPEN":
                try:
                    if float(item["volume"]) + 1e-8 < float(row["volume"]):
                        continue
                except (TypeError, ValueError, OverflowError):
                    continue
            if row["command_type"] == "CLOSE":
                if (
                    item.get("magic") != row["position_magic"]
                    or str(item.get("position_id") or "") != str(row["position_identifier"] or row["position_ticket"] or "")
                ):
                    continue
                # Session-owned Quick/Long closes must retain their immutable
                # strategy tag. Legacy KITT positions use the EA's KITT-MGMT tag.
                original_tag = str(row["position_comment"] or "").split(":", 1)[0]
                observed_comment = str(item.get("comment") or "")
                if original_tag.startswith(("KQ", "KL")):
                    if not observed_comment.startswith(original_tag + ":"):
                        continue
                elif not observed_comment.startswith("KITT-MGMT:"):
                    continue
                try:
                    observed_volume = float(item["volume"])
                    requested_volume = float(row["close_volume"] or 0)
                    if not math.isfinite(observed_volume) or observed_volume <= 0 or requested_volume <= 0:
                        continue
                    if observed_volume + 1e-8 < requested_volume:
                        # A broker-confirmed partial close is useful recovery
                        # evidence, but it is not completion. Keep the command
                        # UNKNOWN (never redeliver it) and retain the greatest
                        # cumulative volume observed across reconnect snapshots.
                        if row["state"] not in {"DELIVERED", "UNKNOWN"}:
                            continue
                        prior_volume = float(row["filled_volume"] or 0)
                        if observed_volume + 1e-8 < prior_volume:
                            continue
                        partial_result = {
                            "source": "BROKER_HEARTBEAT_RECONCILIATION",
                            "status": "PARTIAL_FILL_RECONCILIATION",
                            "requested_volume": requested_volume,
                            "observed_volume": observed_volume,
                            "remaining_volume": max(0.0, requested_volume - observed_volume),
                            "reconciliation_required": True,
                        }
                        changed = db.execute("""
                            UPDATE mt5_execution_commands
                            SET state='UNKNOWN', terminal_ticket=?, fill_price=?,
                                filled_volume=?, result_json=?, updated_at=?
                            WHERE command_id=? AND profile_id=?
                              AND state IN ('DELIVERED','UNKNOWN')
                        """, (
                            item["ticket"] or None, float(item["price"]), observed_volume,
                            json.dumps(partial_result, sort_keys=True), now,
                            row["command_id"], profile_id,
                        )).rowcount
                        matched += 1
                        updated += int(bool(changed))
                        continue
                except (TypeError, ValueError, OverflowError):
                    continue
            matched += 1
            try:
                price = float(item["price"])
                volume = float(item["volume"])
                if not math.isfinite(price) or price <= 0 or not math.isfinite(volume) or volume <= 0:
                    continue
            except (TypeError, ValueError, OverflowError):
                continue
            changed = db.execute("""
                UPDATE mt5_execution_commands
                SET state='EXECUTED', terminal_ticket=?, fill_price=?,
                    filled_volume=?, result_json=?, updated_at=?
                WHERE command_id=? AND profile_id=?
                  AND state IN ('QUEUED','DELIVERED','UNKNOWN')
            """, (
                item["ticket"] or None, price, volume,
                json.dumps({"source": "BROKER_HEARTBEAT_RECONCILIATION",
                            "evidence": item.get("source", "MANAGEMENT_DEAL_HISTORY")}, sort_keys=True),
                now, row["command_id"], profile_id,
            )).rowcount
            updated += int(bool(changed))
    return {"matched": matched, "updated": updated}


def get_execution_command_reconciliation_status(
    profile_id: str, *, broker: str, account_id: str, server_name: str,
) -> dict[str, Any]:
    """Report unresolved broker commands after heartbeat reconciliation."""
    initialise_execution_command_schema()
    with get_connection() as db:
        rows = db.execute("""
            SELECT command_type, state, COUNT(*) AS count
            FROM mt5_execution_commands
            WHERE profile_id=? AND broker=? AND account_id=?
              AND lower(server_name)=lower(?)
              AND state IN ('QUEUED','DELIVERED','UNKNOWN')
            GROUP BY command_type,state
        """, (profile_id, broker, str(account_id), str(server_name))).fetchall()
    by_type: dict[str, int] = {}
    details = []
    for row in rows:
        kind = str(row["command_type"] or "UNKNOWN")
        count = int(row["count"] or 0)
        by_type[kind] = by_type.get(kind, 0) + count
        details.append({"command_type": kind, "state": row["state"], "count": count})
    unresolved = sum(by_type.values())
    return {
        "status": "clear" if unresolved == 0 else "pending",
        "unresolved_count": unresolved,
        "by_command_type": by_type,
        "details": details,
    }


def queue_demo_position_management(
    profile_id: str, *, action: str, position_ticket: str,
    position_identifier: str | None = None,
    stop_loss: float | None = None, take_profit: float | None = None,
    close_volume: float | None = None,
    owner_magic: int | None = None,
    owner_comment: str | None = None,
    owner_strategy: str = "QUICK",
    long_account_id: str | None = None,
) -> dict[str, Any]:
    """Queue a tightly validated MT5 position modify/close command."""
    _require_broker_commands_enabled()
    if action not in {"MODIFY", "CLOSE"}:
        raise ValueError("Position action must be MODIFY or CLOSE.")
    if owner_strategy not in {"QUICK", "LONG"}:
        raise ValueError("Position command owner must be QUICK or LONG.")
    if owner_strategy == "LONG" and (not isinstance(long_account_id, str) or not long_account_id.startswith("KL")):
        raise ValueError("Long position commands require a persistent Long account identity.")
    if not isinstance(position_ticket, str) or not position_ticket.isdigit() or len(position_ticket) > 32:
        raise ValueError("A numeric MT5 position ticket is required.")
    binding = get_profile_broker(profile_id)
    bridge = get_bridge_status(profile_id)
    if not _position_management_terminal(profile_id, binding, bridge):
        raise ValueError("Position management requires a matching authenticated MT5 account and the corresponding EA account-mode switch.")
    position = next((p for p in bridge.get("positions", [])
                    if str(p.get("ticket")) == position_ticket), None)
    if not isinstance(position, dict):
        raise ValueError("The selected position is not present in the latest authenticated MT5 snapshot.")
    actual_position_identifier = str(position.get("position_id") or "")
    if not actual_position_identifier.isdigit() or len(actual_position_identifier) > 32:
        raise ValueError("The selected position is missing its stable MT5 position identifier.")
    if position_identifier is not None and str(position_identifier) != actual_position_identifier:
        raise ValueError("The selected position identifier changed; refresh the broker snapshot before management.")
    actual_magic = int(position.get("magic") or 0)
    actual_comment = str(position.get("comment") or "")
    if owner_magic is None and owner_comment is None:
        if not actual_comment.startswith("KITT:") or actual_magic <= 0:
            raise ValueError("Only positions opened by the KITT execution engine can be managed.")
    elif (
        isinstance(owner_magic, bool) or not isinstance(owner_magic, int) or owner_magic <= 0
        or not isinstance(owner_comment, str) or not owner_comment
        or actual_magic != owner_magic or actual_comment != owner_comment
    ):
        raise ValueError("Position does not match the supplied immutable session ownership identity.")
    symbol = position.get("symbol")
    direction = position.get("direction")
    instrument = next((x for x in bridge.get("instruments", []) if x.get("symbol") == symbol), None)
    if symbol not in {"EURUSD", "XAUUSD"} or direction not in {"BUY", "SELL"} or not instrument:
        raise ValueError("Position symbol or broker contract is outside the KITT allowlist.")
    current = float(position.get("price_current") or 0)
    old_sl = float(position.get("stop_loss") or 0)
    old_tp = float(position.get("take_profit") or 0)
    current_volume = float(position.get("volume") or 0)
    if not all(math.isfinite(v) and v > 0 for v in (current, current_volume)):
        raise ValueError("Current position snapshot is invalid.")
    if action == "MODIFY":
        if stop_loss is None or not math.isfinite(float(stop_loss)) or float(stop_loss) <= 0:
            raise ValueError("A finite positive stop-loss is mandatory for modification.")
        new_sl = float(stop_loss)
        if direction == "BUY":
            if new_sl >= current or (0 < old_sl < current and new_sl <= old_sl):
                raise ValueError("BUY stop modification must tighten protection on a valid existing stop; an invalid stop may only be replaced by a valid protective level.")
        else:
            if new_sl <= current or (old_sl > current and new_sl >= old_sl):
                raise ValueError("SELL stop modification must tighten protection on a valid existing stop; an invalid stop may only be replaced by a valid protective level.")
        new_tp = old_tp if take_profit is None else float(take_profit)
        if not math.isfinite(new_tp) or new_tp <= 0:
            raise ValueError("A valid existing or replacement take-profit is required.")
        if (direction == "BUY" and new_tp <= current) or (direction == "SELL" and new_tp >= current):
            raise ValueError("Take-profit must remain on the profitable side of the market.")
        tick_size = float(instrument.get("trade_tick_size") or 0)
        if not math.isfinite(tick_size) or tick_size <= 0:
            raise ValueError("Fresh broker tick-size metadata is required for stop modification.")
        if (
            abs(round(new_sl / tick_size) * tick_size - new_sl) > tick_size * 0.01
            or abs(round(new_tp / tick_size) * tick_size - new_tp) > tick_size * 0.01
        ):
            raise ValueError("Stop-loss and take-profit must align to the broker tick size.")
        command_volume = current_volume
    else:
        if close_volume is None or not math.isfinite(float(close_volume)) or float(close_volume) <= 0:
            raise ValueError("A positive close volume is required.")
        command_volume = float(close_volume)
        step = float(instrument.get("volume_step") or 0)
        minimum = float(instrument.get("volume_min") or 0)
        if step <= 0 or minimum <= 0:
            raise ValueError("Fresh broker volume constraints are required.")
        if command_volume > current_volume + 1e-9 or command_volume < minimum:
            raise ValueError("Close volume must be within the current position and broker minimum.")
        if abs(round(command_volume / step) * step - command_volume) > step * 0.01:
            raise ValueError("Close volume does not match the broker volume step.")
        new_sl, new_tp = old_sl, old_tp

    now = _now()
    expires = (now + timedelta(minutes=2)).isoformat()
    command_id = uuid.uuid4().hex
    with get_connection() as db:
        # Serialize duplicate detection and insertion. Without this write lock,
        # simultaneous client retries could queue two closes for the same ticket.
        db.execute("BEGIN IMMEDIATE")
        conflicting_action = "MODIFY" if action == "CLOSE" else "CLOSE"
        conflicts = db.execute("""
            SELECT command_id, state, expires_at
            FROM mt5_execution_commands
            WHERE profile_id=? AND broker=? AND account_id=? AND lower(server_name)=lower(?)
              AND command_type=?
              AND (position_identifier=? OR (position_identifier IS NULL AND position_ticket=?))
              AND owner_strategy=? AND long_account_id IS ?
              AND position_magic=? AND position_comment=?
              AND (
                    state IN ('DELIVERED','UNKNOWN')
                    OR (state='QUEUED' AND expires_at>?)
              )
            ORDER BY created_at DESC
        """, (
            profile_id, binding["broker"], str(binding["account_id"]), str(bridge["server"]),
            conflicting_action, actual_position_identifier, position_ticket,
            owner_strategy, long_account_id, actual_magic, actual_comment,
            now.isoformat(),
        )).fetchall()
        unresolved_conflicts = [
            row for row in conflicts if row["state"] in {"DELIVERED", "UNKNOWN"}
        ]
        if unresolved_conflicts:
            raise ValueError(
                f"An unresolved {conflicting_action} command exists for this position; "
                "reconcile its MT5 acknowledgement before issuing a conflicting command."
            )
        if action == "MODIFY" and conflicts:
            raise ValueError(
                "A pending CLOSE command already owns this position; stop modification is blocked."
            )
        if action == "CLOSE" and conflicts:
            # A not-yet-delivered stop update can be safely superseded by a
            # close. Never cancel DELIVERED/UNKNOWN work: its terminal outcome
            # must be reconciled before a conflicting close is considered.
            db.execute("""
                UPDATE mt5_execution_commands
                SET state='EXPIRED', result_json=?, updated_at=?
                WHERE command_id IN (
                    SELECT command_id FROM mt5_execution_commands
                    WHERE profile_id=? AND broker=? AND account_id=? AND lower(server_name)=lower(?)
                      AND command_type='MODIFY'
                      AND (position_identifier=? OR (position_identifier IS NULL AND position_ticket=?))
                      AND owner_strategy=? AND long_account_id IS ?
                      AND position_magic=? AND position_comment=?
                      AND state='QUEUED' AND expires_at>?
                )
            """, (
                json.dumps({
                    "reason": "Superseded by a higher-priority position CLOSE command before MT5 delivery.",
                    "superseded_by": "CLOSE",
                }),
                now.isoformat(), profile_id, binding["broker"], str(binding["account_id"]),
                str(bridge["server"]), actual_position_identifier, position_ticket,
                owner_strategy, long_account_id, actual_magic, actual_comment,
                now.isoformat(),
            ))
        existing = db.execute("""
            SELECT command_id, state, expires_at, close_volume, volume
            FROM mt5_execution_commands
            WHERE profile_id=? AND broker=? AND account_id=? AND lower(server_name)=lower(?)
              AND command_type=?
              AND (position_identifier=? OR (position_identifier IS NULL AND position_ticket=?))
              AND owner_strategy=? AND long_account_id IS ?
              AND position_magic=? AND position_comment=?
              AND (
                    state IN ('DELIVERED','UNKNOWN')
                    OR (state='QUEUED' AND expires_at>?)
              )
            ORDER BY created_at DESC LIMIT 1
        """, (
            profile_id, binding["broker"], str(binding["account_id"]), str(bridge["server"]),
            action, actual_position_identifier, position_ticket, owner_strategy, long_account_id,
            actual_magic, actual_comment, now.isoformat(),
        )).fetchone()
        if existing is not None:
            existing_volume = (
                existing["close_volume"] if action == "CLOSE" else existing["volume"]
            )
            return {
                "command_id": existing["command_id"], "command_type": action,
                "position_ticket": position_ticket, "position_identifier": actual_position_identifier,
                "state": existing["state"],
                "expires_at": existing["expires_at"], "position_volume": current_volume,
                "requested_volume": float(existing_volume), "already_queued": True,
            }
        db.execute("""
            INSERT INTO mt5_execution_commands (
                command_id, profile_id, signal_id, broker, account_id, server_name,
                command_type, owner_strategy, long_account_id, position_ticket, position_identifier, close_volume, position_magic, position_comment,
                symbol, direction, volume, entry_price, max_entry_deviation, stop_loss, take_profit,
                risk_percent, risk_cash, estimated_margin, state, expires_at,
                created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            command_id, profile_id, "position:" + position_ticket + ":" + command_id,
            binding["broker"], str(binding["account_id"]), str(bridge["server"]),
            action, owner_strategy, long_account_id, position_ticket, actual_position_identifier,
            command_volume if action == "CLOSE" else None, actual_magic, actual_comment,
            symbol, direction, command_volume, current, 0.0, new_sl, new_tp,
            0.0, 0.0, 0.0, "QUEUED", expires, now.isoformat(), now.isoformat(),
        ))
    return {"command_id": command_id, "command_type": action,
            "position_ticket": position_ticket, "position_identifier": actual_position_identifier,
            "state": "QUEUED",
            "expires_at": expires, "position_volume": current_volume,
            "requested_volume": command_volume}



def queue_long_trading_entry(profile_id: str, signal_id: str) -> dict[str, Any]:
    """Queue an acknowledged setup under Long-only ownership and aggregate risk controls."""
    if not BROKER_ORDER_SUBMISSION_ENABLED:
        raise ValueError("Broker order submission is disabled during strategy validation.")
    from app.services.long_trading_ownership import (
        bind_long_trading_account, get_long_trading_ownership,
        identify_long_positions, read_long_trading_risk_limits,
        read_live_long_execution_permission,
    )
    if not isinstance(signal_id, str) or not signal_id.strip() or len(signal_id) > 64:
        raise ValueError("A valid approved signal ID is required.")
    _require_broker_commands_enabled()
    binding = get_profile_broker(profile_id)
    bridge = get_bridge_status(profile_id)
    ownership = get_long_trading_ownership(profile_id) or bind_long_trading_account(profile_id)
    from app.services.long_trading_ownership import read_long_trading_activation
    if read_long_trading_activation(profile_id).get("enabled") is not True:
        raise ValueError("Long Trading runtime must be explicitly activated for this broker account.")
    if not _position_management_terminal(profile_id, binding, bridge):
        raise ValueError("Long Trading requires a fresh authenticated matching MT5 terminal.")
    if bridge.get("positions_truncated") is not False:
        raise ValueError("Long entry requires a complete, non-truncated broker position snapshot.")
    if bridge.get("account_trade_mode") == "REAL":
        permission = read_live_long_execution_permission(profile_id)
        if permission.get("armed") is not True:
            raise ValueError("Long Live execution requires its own explicit account-bound permission.")
        risk_percent = float(permission["risk_percent"])
    elif _demo_entry_terminal(binding, bridge):
        risk_percent = None
    else:
        raise ValueError("Long entries require a verified DEMO terminal with its EA entry switch armed, or a separately armed REAL account permission.")
    if (bridge.get("broker") != ownership["broker"] or
        str(bridge.get("account_id") or "") != ownership["broker_account_id"] or
        str(bridge.get("server") or "").casefold() != ownership["server_name"].casefold()):
        raise ValueError("Long Trading account identity changed; reconcile before entry.")
    with get_connection() as db:
        row = db.execute("SELECT * FROM live_bridge_signals WHERE profile_id=? AND signal_id=?",
                         (profile_id, signal_id)).fetchone()
    if row is None:
        raise ValueError("Approved setup signal was not found.")
    signal = dict(row)
    if signal.get("owner_strategy") != "LONG":
        raise ValueError("This acknowledged signal is not assigned to Long Trading.")
    if signal.get("state") != "ACKNOWLEDGED":
        raise ValueError("The terminal must acknowledge the setup before Long execution.")
    readiness = assess_market_entry_readiness(str(signal.get("symbol") or ""), bridge, direction=signal.get("direction"))
    if readiness.get("ready") is not True:
        blockers = (readiness.get("policy") or {}).get("resume_blockers", [])
        raise ValueError(
            "Market Director is holding Long entry: "
            + ", ".join(str(item) for item in blockers[:5])
        )
    if signal.get("broker") != ownership["broker"] or str(signal.get("account_id")) != ownership["broker_account_id"]:
        raise ValueError("Approved setup belongs to a different broker account.")
    lifecycle = get_setup_lifecycle(signal["setup_id"])
    if str((lifecycle or {}).get("status") or "").upper() not in {"PENDING", "ACTIVE"}:
        raise ValueError("Setup lifecycle is no longer eligible for Long execution.")
    instrument = next((x for x in bridge.get("instruments", []) if x.get("symbol") == signal["symbol"]), None)
    if not isinstance(instrument, dict) or instrument.get("quote_usable") is not True:
        raise ValueError("A fresh usable quote is required.")
    bid, ask = float(instrument["bid"]), float(instrument["ask"])
    if signal["direction"] == "BUY" and bid <= float(signal["stop_loss"]):
        raise ValueError("BUY stop-loss has already been crossed.")
    if signal["direction"] == "SELL" and ask >= float(signal["stop_loss"]):
        raise ValueError("SELL stop-loss has already been crossed.")
    atr = float(json.loads(signal["risk_assessment_json"]).get("atr") or 0)
    if not math.isfinite(atr) or atr <= 0:
        raise ValueError("Long entry requires a finite positive approved ATR.")
    if abs((bid + ask) / 2 - float(signal["entry_price"])) > atr * 0.5:
        raise ValueError("Long entry quote moved outside the approved entry-drift limit.")
    target = signal.get("target_1")
    if target is None:
        raise ValueError("Long entry requires an approved first take-profit.")
    target = float(target)
    if (signal["direction"] == "BUY" and target <= ask) or (signal["direction"] == "SELL" and target >= bid):
        raise ValueError("Long first take-profit is no longer valid.")
    limits = read_long_trading_risk_limits(profile_id)
    risk_percent = float(risk_percent if risk_percent is not None else limits["risk_percent"])
    if risk_percent > float(limits["risk_percent"]):
        raise ValueError("Live Long risk exceeds the configured Long per-position risk limit.")
    sizing = _size_from_snapshot(signal, bridge, instrument, risk_percent)
    history = get_bridge_deal_history(profile_id, limit=10_000)
    owned = identify_long_positions(profile_id, bridge)["owned_positions"]
    from app.services.long_trading_risk import position_stop_risk_cash
    open_risk_cash = 0.0
    for position in owned:
        spec = next((x for x in bridge.get("instruments", []) if x.get("symbol") == position.get("symbol")), None)
        if not isinstance(spec, dict):
            raise ValueError("Every open Long position needs verified broker tick-value data.")
        open_risk_cash += position_stop_risk_cash(position, spec)
    now = _now()
    expiry = datetime.fromisoformat(str(signal["expires_at"]).replace("Z", "+00:00"))
    if expiry.tzinfo is None or expiry <= now:
        raise ValueError("Approved Long setup has expired.")
    expires = min(expiry, now + timedelta(minutes=2))
    with get_connection() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT * FROM mt5_execution_commands WHERE profile_id=? AND signal_id=?",
                              (profile_id, signal_id)).fetchone()
        if existing:
            if existing["owner_strategy"] != "LONG" or existing["long_account_id"] != ownership["comment_tag"]:
                raise ValueError("This signal is already assigned to another execution workflow.")
            return dict(existing)
        pending = db.execute("""SELECT COUNT(*) AS n,
                COALESCE(SUM(risk_cash),0) AS risk,
                COALESCE(SUM(estimated_margin),0) AS margin,
                MIN(risk_cash) AS min_risk, COUNT(risk_cash) AS risk_rows,
                MIN(estimated_margin) AS min_margin, COUNT(estimated_margin) AS margin_rows
            FROM mt5_execution_commands WHERE profile_id=? AND long_account_id=?
            AND owner_strategy='LONG' AND command_type='OPEN'
            AND (
                state='UNKNOWN'
                OR (state IN ('QUEUED','DELIVERED') AND expires_at>?)
            )""",
            (profile_id, ownership["comment_tag"], now.isoformat())).fetchone()
        pending_count = int(pending["n"] or 0)
        pending_risk = float(pending["risk"] or 0)
        pending_margin = float(pending["margin"] or 0)
        if pending_count and (
            int(pending["risk_rows"] or 0) != pending_count
            or int(pending["margin_rows"] or 0) != pending_count
            or pending["min_risk"] is None or float(pending["min_risk"]) <= 0
            or pending["min_margin"] is None or float(pending["min_margin"]) <= 0
            or not math.isfinite(pending_risk) or not math.isfinite(pending_margin)
        ):
            raise ValueError("Pending Long commands contain incomplete or invalid risk and margin reservations.")
        if len(owned) + pending_count >= int(limits["max_positions"]):
            raise ValueError("Long Trading has reached its independent position limit.")
        equity = float(bridge.get("equity") or 0)
        aggregate = open_risk_cash + pending_risk + sizing["risk_cash"]
        if equity <= 0 or aggregate > equity * float(limits["max_total_risk_percent"]) / 100:
            raise ValueError("Long entry would exceed its independent aggregate risk limit.")
        free_margin = float(bridge.get("free_margin") or 0)
        aggregate_pending_margin = pending_margin + sizing["estimated_margin"]
        if (not math.isfinite(free_margin) or free_margin <= 0
                or aggregate_pending_margin > free_margin * MAX_MARGIN_FRACTION):
            raise ValueError("Long entry would exceed the aggregate pending margin limit.")
        account_risk = evaluate_account_wide_risk(
            profile_id, bridge, history,
            candidate_risk_cash=sizing["risk_cash"], connection=db,
        )
        if account_risk.get("new_positions_allowed") is not True:
            raise ValueError(
                "Account-wide aggregate risk limit guard is holding this Long entry: "
                + ", ".join(account_risk.get("blockers", []))
            )
        duplicate = db.execute("""SELECT 1 FROM mt5_execution_commands
            WHERE profile_id=? AND long_account_id=? AND owner_strategy='LONG'
            AND command_type='OPEN' AND symbol=?
            AND (state='UNKNOWN' OR (state IN ('QUEUED','DELIVERED') AND expires_at>?))
            LIMIT 1""",
            (profile_id, ownership["comment_tag"], signal["symbol"], now.isoformat())).fetchone()
        if duplicate:
            raise ValueError("A Long entry for this instrument is already awaiting broker confirmation.")
        command_id = uuid.uuid4().hex
        db.execute("""INSERT INTO mt5_execution_commands
            (command_id,profile_id,signal_id,broker,account_id,server_name,command_type,
             quick_session_id,owner_strategy,long_account_id,position_magic,position_comment,
             symbol,direction,volume,entry_price,max_entry_deviation,stop_loss,take_profit,
             risk_percent,risk_cash,estimated_margin,state,expires_at,created_at,updated_at)
            VALUES (?,?,?,?,?,?,'OPEN',NULL,'LONG',?,?,?,?,?,?,?,?,?,?,?,?,?,'QUEUED',?,?,?)""",
            (command_id,profile_id,signal_id,ownership["broker"],ownership["broker_account_id"],
             ownership["server_name"],ownership["comment_tag"],ownership["magic_number"],
             ownership["comment_tag"]+":"+command_id[:12],signal["symbol"],signal["direction"],
             sizing["volume"],signal["entry_price"],atr*0.5,signal["stop_loss"],target,
             sizing["risk_percent"],sizing["risk_cash"],sizing["estimated_margin"],
             expires.isoformat(),now.isoformat(),now.isoformat()))
        created = db.execute("SELECT * FROM mt5_execution_commands WHERE command_id=?",
                             (command_id,)).fetchone()
    return dict(created)



def queue_long_position_management(profile_id: str, *, action: str, position_ticket: str,
                                   stop_loss: float | None = None, take_profit: float | None = None,
                                   close_volume: float | None = None) -> dict[str, Any]:
    """Manage only a broker position that matches both persistent Long ownership tags."""
    from app.services.long_trading_ownership import identify_long_positions
    bridge = get_bridge_status(profile_id)
    owned = identify_long_positions(profile_id, bridge)["owned_positions"]
    position = next((p for p in owned if str(p.get("ticket")) == str(position_ticket)), None)
    if position is None:
        raise ValueError("Position is not owned by Long Trading; Quick and manual positions are isolated.")
    ownership = identify_long_positions(profile_id, bridge)["ownership"]
    return queue_demo_position_management(
        profile_id, action=action, position_ticket=position_ticket,
        position_identifier=str(position.get("position_id") or ""),
        stop_loss=stop_loss, take_profit=take_profit, close_volume=close_volume,
        owner_magic=int(ownership["magic_number"]),
        owner_comment=str(position.get("comment") or ""),
        owner_strategy="LONG", long_account_id=str(ownership["comment_tag"]),
    )
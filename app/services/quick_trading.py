from __future__ import annotations

import math
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from typing import Any

from app.db.database import get_connection
from app.services.quick_position_targets import TIER_EQUITY_PERCENTAGES

MIN_PROFIT_TARGET_USD = 10.0
MAX_PROFIT_TARGET_USD = 500_000.0
MAX_SESSION_SECONDS = 60 * 60
MIN_SESSION_SECONDS = 60


def calculate_quick_session_duration_seconds(profit_target_usd: float) -> int:
    """Scale the maximum session window across the agreed profit-target tiers.

    $10 -> 1 min; $1,000 -> 5 min; $10,000 -> 15 min;
    $50,000-$500,000 -> 60 min. Interpolate linearly between tiers.
    """
    target = float(profit_target_usd)
    if not math.isfinite(target) or not MIN_PROFIT_TARGET_USD <= target <= MAX_PROFIT_TARGET_USD:
        raise ValueError("Profit target must be between $10 and $500,000.")
    tiers = (
        (10.0, 60.0),
        (1_000.0, 5 * 60.0),
        (10_000.0, 15 * 60.0),
        (50_000.0, 60 * 60.0),
        (500_000.0, 60 * 60.0),
    )
    for (lower_target, lower_seconds), (upper_target, upper_seconds) in zip(tiers, tiers[1:]):
        if target <= upper_target:
            fraction = (target - lower_target) / (upper_target - lower_target)
            return int(round(lower_seconds + fraction * (upper_seconds - lower_seconds)))
    return MAX_SESSION_SECONDS
ACTIVE_STATUSES = frozenset({"RUNNING", "CLOSING"})


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("Session timestamps must include a timezone.")
    return value.astimezone(timezone.utc).isoformat()


def _parse(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Stored session timestamps must include a timezone.")
    return parsed.astimezone(timezone.utc)


def initialise_quick_session_schema() -> None:
    """Create the session ledger and safely migrate broker sessions to execution mode."""
    create_sql = """
        CREATE TABLE IF NOT EXISTS quick_trading_sessions (
            id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL,
            execution_mode TEXT NOT NULL DEFAULT 'VIRTUAL_DEMO'
                CHECK(execution_mode IN ('VIRTUAL_DEMO', 'BROKER_EXECUTION')),
            profit_target REAL NOT NULL,
            equity_reference REAL,
            profit_trailing_enabled INTEGER NOT NULL DEFAULT 0 CHECK(profit_trailing_enabled IN (0, 1)),
            started_at TEXT NOT NULL,
            deadline_at TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN
                ('RUNNING', 'CLOSING', 'COMPLETED', 'FAILED')),
            realised_pnl REAL NOT NULL DEFAULT 0,
            floating_pnl REAL NOT NULL DEFAULT 0,
            costs REAL NOT NULL DEFAULT 0,
            net_session_pnl REAL NOT NULL DEFAULT 0,
            close_reason TEXT,
            close_requested_at TEXT,
            completed_at TEXT,
            failure_reason TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """
    with get_connection() as db:
        db.execute(create_sql)
        columns = [row["name"] for row in db.execute(
            "PRAGMA table_info(quick_trading_sessions)"
        ).fetchall()]
        if "equity_reference" not in columns:
            db.execute("ALTER TABLE quick_trading_sessions ADD COLUMN equity_reference REAL")
            columns.append("equity_reference")
        if "profit_trailing_enabled" not in columns:
            db.execute(
                "ALTER TABLE quick_trading_sessions "
                "ADD COLUMN profit_trailing_enabled INTEGER NOT NULL DEFAULT 0 "
                "CHECK(profit_trailing_enabled IN (0, 1))"
            )
            columns.append("profit_trailing_enabled")
        if "execution_mode" not in columns:
            db.execute(
                "ALTER TABLE quick_trading_sessions "
                "ADD COLUMN execution_mode TEXT NOT NULL DEFAULT 'VIRTUAL_DEMO'"
            )
            columns.append("execution_mode")

        schema_row = db.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='quick_trading_sessions'"
        ).fetchone()
        table_sql = str(schema_row["sql"] or "") if schema_row else ""
        if "BROKER_EXECUTION" not in table_sql:
            known_columns = {
                "id", "account_id", "execution_mode", "profit_target", "equity_reference",
                "profit_trailing_enabled", "started_at",
                "deadline_at", "status", "realised_pnl", "floating_pnl", "costs",
                "net_session_pnl", "close_reason", "close_requested_at", "completed_at",
                "failure_reason", "created_at", "updated_at",
            }
            unexpected = set(columns) - known_columns
            if unexpected:
                raise RuntimeError(
                    "Quick session schema migration stopped; unexpected columns require a reviewed migration: "
                    + ", ".join(sorted(unexpected))
                )
            index_sql = [
                row["sql"] for row in db.execute(
                    "SELECT sql FROM sqlite_master WHERE type='index' "
                    "AND tbl_name='quick_trading_sessions' AND sql IS NOT NULL"
                ).fetchall()
            ]
            trigger_sql = [
                row["sql"] for row in db.execute(
                    "SELECT sql FROM sqlite_master WHERE type='trigger' "
                    "AND tbl_name='quick_trading_sessions' AND sql IS NOT NULL"
                ).fetchall()
            ]
            foreign_keys = int(db.execute("PRAGMA foreign_keys").fetchone()[0])
            db.execute("PRAGMA foreign_keys=OFF")
            try:
                db.execute("BEGIN IMMEDIATE")
                db.execute("""
                    CREATE TABLE quick_trading_sessions__new (
                        id TEXT PRIMARY KEY,
                        account_id TEXT NOT NULL,
                        execution_mode TEXT NOT NULL DEFAULT 'VIRTUAL_DEMO'
                            CHECK(execution_mode IN ('VIRTUAL_DEMO', 'BROKER_EXECUTION')),
                        profit_target REAL NOT NULL,
                        equity_reference REAL,
                        profit_trailing_enabled INTEGER NOT NULL DEFAULT 0 CHECK(profit_trailing_enabled IN (0, 1)),
                        started_at TEXT NOT NULL,
                        deadline_at TEXT NOT NULL,
                        status TEXT NOT NULL CHECK(status IN
                            ('RUNNING', 'CLOSING', 'COMPLETED', 'FAILED')),
                        realised_pnl REAL NOT NULL DEFAULT 0,
                        floating_pnl REAL NOT NULL DEFAULT 0,
                        costs REAL NOT NULL DEFAULT 0,
                        net_session_pnl REAL NOT NULL DEFAULT 0,
                        close_reason TEXT,
                        close_requested_at TEXT,
                        completed_at TEXT,
                        failure_reason TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                """)
                copy_columns = ", ".join(columns)
                select_columns = ", ".join(
                    "CASE WHEN execution_mode='BROKER_MONITOR_ONLY' "
                    "THEN 'BROKER_EXECUTION' ELSE execution_mode END AS execution_mode"
                    if name == "execution_mode" else name
                    for name in columns
                )
                db.execute(
                    f"INSERT INTO quick_trading_sessions__new ({copy_columns}) "
                    f"SELECT {select_columns} FROM quick_trading_sessions"
                )
                db.execute("DROP TABLE quick_trading_sessions")
                db.execute(
                    "ALTER TABLE quick_trading_sessions__new "
                    "RENAME TO quick_trading_sessions"
                )
                for statement in index_sql + trigger_sql:
                    db.execute(statement)
                db.commit()
            except Exception:
                db.rollback()
                raise
            finally:
                db.execute(f"PRAGMA foreign_keys={foreign_keys}")
        ownership_table = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='quick_session_execution_ownership'"
        ).fetchone()
        if ownership_table is not None:
            db.execute("""
                UPDATE quick_trading_sessions
                SET execution_mode='BROKER_EXECUTION'
                WHERE id IN (
                    SELECT session_id FROM quick_session_execution_ownership
                )
            """)
        db.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_quick_session_one_active
            ON quick_trading_sessions(account_id)
            WHERE status IN ('RUNNING', 'CLOSING')
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_quick_sessions_account_started
            ON quick_trading_sessions(account_id, started_at)
        """)

def _session_dict(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    result = dict(row)
    result["target_reached"] = result["net_session_pnl"] >= result["profit_target"]
    result["profit_trailing_enabled"] = bool(result.get("profit_trailing_enabled", 0))
    result["session_duration_seconds"] = max(
        0, int((_parse(result["deadline_at"]) - _parse(result["started_at"])).total_seconds())
    )
    reference = result.get("equity_reference")
    try:
        reference_value = float(reference)
    except (TypeError, ValueError, OverflowError):
        reference_value = 0.0
    if not isinstance(reference, bool) and math.isfinite(reference_value) and reference_value > 0:
        result["position_profit_targets"] = {
            tier: round(reference_value * percent / 100.0, 8)
            for tier, percent in TIER_EQUITY_PERCENTAGES.items()
        }
    else:
        result["position_profit_targets"] = None
    now = _now()
    started = _parse(result["started_at"])
    deadline = _parse(result["deadline_at"])
    result["elapsed_seconds"] = max(0, int((now - started).total_seconds()))
    result["remaining_seconds"] = (
        max(0, int((deadline - now).total_seconds()))
        if result["status"] in ACTIVE_STATUSES else 0
    )
    return result


def start_quick_session(
    account_id: str, profit_target: float, *,
    execution_mode: str = "VIRTUAL_DEMO", equity_reference: float | None = None,
    profit_trailing_enabled: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    if not isinstance(account_id, str) or not account_id.strip():
        raise ValueError("An account ID is required.")
    if isinstance(profit_target, bool):
        raise ValueError("Profit target must be a finite USD amount.")
    try:
        target = float(profit_target)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("Profit target must be a finite USD amount.")
    if not math.isfinite(target) or not MIN_PROFIT_TARGET_USD <= target <= MAX_PROFIT_TARGET_USD:
        raise ValueError("Profit target must be between $10 and $500,000.")
    reference = None
    if equity_reference is not None:
        if isinstance(equity_reference, bool):
            raise ValueError("Equity reference must be a finite positive account-equity value.")
        try:
            reference = float(equity_reference)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("Equity reference must be a finite positive account-equity value.")
        if not math.isfinite(reference) or reference <= 0:
            raise ValueError("Equity reference must be a finite positive account-equity value.")
    if not isinstance(profit_trailing_enabled, bool):
        raise ValueError("Per-session profit trailing preference must be a boolean.")
    mode = str(execution_mode or "").strip().upper()
    if mode not in {"VIRTUAL_DEMO", "BROKER_EXECUTION"}:
        raise ValueError("Quick Trading execution mode must be VIRTUAL_DEMO or BROKER_EXECUTION.")
    started = now or _now()
    timestamp = _iso(started)
    session_duration_seconds = calculate_quick_session_duration_seconds(target)
    deadline = started.astimezone(timezone.utc) + timedelta(seconds=session_duration_seconds)
    session_id = str(uuid.uuid4())
    expire_quick_sessions(now=started)
    initialise_quick_session_schema()
    try:
        with get_connection() as db:
            db.execute("""
                INSERT INTO quick_trading_sessions (
                    id, account_id, execution_mode, profit_target, equity_reference,
                    profit_trailing_enabled, started_at, deadline_at, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'RUNNING', ?, ?)
            """, (
                session_id, account_id.strip(), mode, target, reference,
                int(profit_trailing_enabled), timestamp, _iso(deadline), timestamp, timestamp,
            ))
            row = db.execute("SELECT * FROM quick_trading_sessions WHERE id = ?", (session_id,)).fetchone()
    except sqlite3.IntegrityError as error:
        if "idx_quick_session_one_active" in str(error) or "UNIQUE constraint failed" in str(error):
            raise ValueError("This account already has an active Quick Trading session.") from error
        raise
    return _session_dict(row)


def expire_quick_sessions(*, now: datetime | None = None) -> int:
    """Move elapsed RUNNING sessions into CLOSING; never assume positions are flat."""
    current = _iso(now or _now())
    initialise_quick_session_schema()
    with get_connection() as db:
        cursor = db.execute("""
            UPDATE quick_trading_sessions
            SET status = 'CLOSING',
                close_reason = 'MAXIMUM_DURATION_REACHED',
                close_requested_at = COALESCE(close_requested_at, ?),
                updated_at = ?
            WHERE status = 'RUNNING'
              AND julianday(deadline_at) <= julianday(?)
        """, (current, current, current))
        return int(cursor.rowcount)


def get_quick_session(session_id: str) -> dict[str, Any] | None:
    expire_quick_sessions()
    initialise_quick_session_schema()
    with get_connection() as db:
        row = db.execute("SELECT * FROM quick_trading_sessions WHERE id = ?", (session_id,)).fetchone()
    return _session_dict(row)


def get_active_quick_session(account_id: str) -> dict[str, Any] | None:
    expire_quick_sessions()
    initialise_quick_session_schema()
    with get_connection() as db:
        row = db.execute("""
            SELECT * FROM quick_trading_sessions
            WHERE account_id = ? AND status IN ('RUNNING', 'CLOSING')
            ORDER BY started_at DESC LIMIT 1
        """, (account_id,)).fetchone()
    return _session_dict(row)


def get_latest_quick_session(account_id: str) -> dict[str, Any] | None:
    if not isinstance(account_id, str) or not account_id.strip():
        raise ValueError("A demo account ID is required.")
    expire_quick_sessions()
    initialise_quick_session_schema()
    with get_connection() as db:
        row = db.execute(
            """SELECT * FROM quick_trading_sessions
               WHERE account_id = ?
               ORDER BY started_at DESC, created_at DESC LIMIT 1""",
            (account_id.strip(),),
        ).fetchone()
    return _session_dict(row) if row else None


def list_active_quick_sessions(execution_mode: str | None = None) -> list[dict[str, Any]]:
    expire_quick_sessions()
    initialise_quick_session_schema()
    with get_connection() as db:
        if execution_mode is None:
            rows = db.execute(
                """SELECT * FROM quick_trading_sessions
                   WHERE status IN ('RUNNING', 'CLOSING')
                   ORDER BY started_at ASC"""
            ).fetchall()
        else:
            mode = str(execution_mode).strip().upper()
            if mode not in {"VIRTUAL_DEMO", "BROKER_EXECUTION"}:
                raise ValueError("Unsupported Quick Trading execution mode.")
            rows = db.execute(
                """SELECT * FROM quick_trading_sessions
                   WHERE status IN ('RUNNING', 'CLOSING') AND execution_mode = ?
                   ORDER BY started_at ASC""",
                (mode,),
            ).fetchall()
    return [_session_dict(row) for row in rows]


def evaluate_quick_session(session_id: str, *, realised_pnl: float, floating_pnl: float,
                           costs: float = 0.0, now: datetime | None = None) -> dict[str, Any]:
    """Persist session-scoped net P/L and request closure at target/deadline; never sends orders."""
    values = (realised_pnl, floating_pnl, costs)
    try:
        parsed = [float(value) for value in values]
    except (TypeError, ValueError):
        raise ValueError("Session P/L values must be finite numbers.")
    if any(isinstance(value, bool) or not math.isfinite(value) for value in parsed):
        raise ValueError("Session P/L values must be finite numbers.")
    realised, floating, charges = parsed
    if charges < 0:
        raise ValueError("Costs cannot be negative.")
    current = now or _now()
    current_iso = _iso(current)
    initialise_quick_session_schema()
    with get_connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM quick_trading_sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            raise ValueError("Quick Trading session was not found.")
        if row["status"] != "RUNNING":
            return _session_dict(row)
        net = realised + floating - charges
        reason = "PROFIT_TARGET_REACHED" if net >= float(row["profit_target"]) else None
        if reason is None and current.astimezone(timezone.utc) >= _parse(row["deadline_at"]):
            reason = "MAXIMUM_DURATION_REACHED"
        status = "CLOSING" if reason else "RUNNING"
        db.execute("""
            UPDATE quick_trading_sessions
            SET realised_pnl = ?, floating_pnl = ?, costs = ?, net_session_pnl = ?,
                status = ?, close_reason = ?, close_requested_at = ?, updated_at = ?
            WHERE id = ? AND status = 'RUNNING'
        """, (realised, floating, charges, net, status, reason, current_iso if reason else None,
              current_iso, session_id))
        updated = db.execute("SELECT * FROM quick_trading_sessions WHERE id = ?", (session_id,)).fetchone()
    return _session_dict(updated)



def request_quick_session_close_if_deadline(
    session_id: str, *, now: datetime | None = None,
) -> dict[str, Any]:
    """Request deadline closure without treating stale P/L as a fresh measurement."""
    current = now or _now()
    current_iso = _iso(current)
    initialise_quick_session_schema()
    with get_connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM quick_trading_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if row is None:
            raise ValueError("Quick Trading session was not found.")
        if row["status"] != "RUNNING" or current.astimezone(timezone.utc) < _parse(row["deadline_at"]):
            return _session_dict(row)
        db.execute("""
            UPDATE quick_trading_sessions
            SET status = 'CLOSING',
                close_reason = 'MAXIMUM_DURATION_REACHED',
                close_requested_at = ?,
                updated_at = ?
            WHERE id = ? AND status = 'RUNNING'
        """, (current_iso, current_iso, session_id))
        updated = db.execute(
            "SELECT * FROM quick_trading_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    return _session_dict(updated)


def complete_quick_session(session_id: str, *, all_session_positions_closed: bool,
                            now: datetime | None = None) -> dict[str, Any]:
    """Complete only after an execution adapter confirms all session-owned positions are closed."""
    if all_session_positions_closed is not True:
        raise ValueError("Session cannot complete while any session position remains open.")
    timestamp = _iso(now or _now())
    initialise_quick_session_schema()
    with get_connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM quick_trading_sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            raise ValueError("Quick Trading session was not found.")
        if row["status"] == "COMPLETED":
            return _session_dict(row)
        if row["status"] != "CLOSING":
            raise ValueError("Quick Trading session must be closing before completion.")
        db.execute("""
            UPDATE quick_trading_sessions
            SET status = 'COMPLETED', completed_at = ?, updated_at = ?
            WHERE id = ? AND status = 'CLOSING'
        """, (timestamp, timestamp, session_id))
        updated = db.execute("SELECT * FROM quick_trading_sessions WHERE id = ?", (session_id,)).fetchone()
    return _session_dict(updated)


def fail_quick_session(session_id: str, reason: str, *,
                       all_session_positions_closed: bool = False) -> dict[str, Any]:
    """Record an execution failure without releasing the account lock if positions may remain."""
    message = str(reason or "").strip()
    if not message:
        raise ValueError("A failure reason is required.")
    if not isinstance(all_session_positions_closed, bool):
        raise ValueError("Position-closure confirmation must be boolean.")
    timestamp = _iso(_now())
    terminal_status = "FAILED" if all_session_positions_closed else "CLOSING"
    initialise_quick_session_schema()
    with get_connection() as db:
        db.execute("""
            UPDATE quick_trading_sessions
            SET status = ?, failure_reason = ?, close_reason = 'EXECUTION_FAILURE',
                close_requested_at = COALESCE(close_requested_at, ?), updated_at = ?
            WHERE id = ? AND status IN ('RUNNING', 'CLOSING')
        """, (terminal_status, message[:500], timestamp, timestamp, session_id))
        row = db.execute("SELECT * FROM quick_trading_sessions WHERE id = ?", (session_id,)).fetchone()
    if row is None:
        raise ValueError("Quick Trading session was not found.")
    return _session_dict(row)


def derive_broker_sizing_inputs(*, entry_price: float, stop_loss: float,
                                  direction: str, leverage: int, account_currency: str,
                                  instrument: dict[str, Any]) -> dict[str, Any]:
    """Derive per-lot risk and margin only from live broker contract metadata."""
    def finite_positive(name: str, value: Any) -> float:
        if isinstance(value, bool):
            raise ValueError(f"{name} must be a finite positive number.")
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise ValueError(f"{name} must be a finite positive number.")
        if not math.isfinite(number) or number <= 0:
            raise ValueError(f"{name} must be a finite positive number.")
        return number

    entry = finite_positive("entry_price", entry_price)
    stop = finite_positive("stop_loss", stop_loss)
    leverage_value = finite_positive("leverage", leverage)
    if not float(leverage_value).is_integer() or not 1 <= leverage_value <= 5000:
        raise ValueError("Leverage must be an integer between 1 and 5000.")
    if not isinstance(instrument, dict):
        raise ValueError("A broker instrument metadata object is required.")

    symbol = str(instrument.get("symbol", "")).upper()
    side = str(direction or "").upper()
    if side not in {"BUY", "SELL"}:
        raise ValueError("Direction must be BUY or SELL.")
    currency = str(account_currency or "").upper()
    profit_currency = str(instrument.get("currency_profit") or "").upper()
    margin_currency = str(instrument.get("currency_margin") or "").upper()
    if symbol not in {"EURUSD", "XAUUSD"}:
        raise ValueError("Only EURUSD and XAUUSD broker metadata is supported.")
    if currency != "USD" or profit_currency != currency:
        raise ValueError("Sizing currently requires USD account and profit currencies.")
    if margin_currency not in {symbol[:3], symbol[3:], "USD"}:
        raise ValueError("Broker margin currency requires an unsupported conversion path.")

    if side == "BUY" and stop >= entry:
        raise ValueError("A BUY stop loss must be below the entry price.")
    if side == "SELL" and stop <= entry:
        raise ValueError("A SELL stop loss must be above the entry price.")

    tick_size = finite_positive("trade_tick_size", instrument.get("trade_tick_size"))
    tick_value_loss = finite_positive(
        "trade_tick_value_loss", instrument.get("trade_tick_value_loss")
    )
    contract_size = finite_positive("contract_size", instrument.get("contract_size"))
    margin_field = "margin_per_lot_buy" if side == "BUY" else "margin_per_lot_sell"
    margin_per_lot = finite_positive(margin_field, instrument.get(margin_field))
    volume_min = finite_positive("volume_min", instrument.get("volume_min"))
    volume_max = finite_positive("volume_max", instrument.get("volume_max"))
    volume_step = finite_positive("volume_step", instrument.get("volume_step"))
    if volume_max < volume_min or volume_step > volume_max:
        raise ValueError("Broker volume constraints are inconsistent.")

    # Round risk distance UP to a whole broker tick so sizing cannot understate
    # exposure when a strategy price is not aligned to the symbol's tick grid.
    exact_risk_ticks = (
        abs(Decimal(str(entry_price)) - Decimal(str(stop_loss)))
        / Decimal(str(tick_size))
    )
    risk_ticks = int(exact_risk_ticks.to_integral_value(rounding=ROUND_CEILING))
    tick_decimal = Decimal(str(tick_size))
    entry_decimal = Decimal(str(entry_price))
    if entry_decimal % tick_decimal != 0:
        raise ValueError("Entry price must align to the broker tick size.")
    normalized_stop = (
        entry_decimal - risk_ticks * tick_decimal
        if side == "BUY"
        else entry_decimal + risk_ticks * tick_decimal
    )
    loss_per_lot = risk_ticks * tick_value_loss
    if not math.isfinite(loss_per_lot) or loss_per_lot <= 0:
        raise ValueError("Entry and stop must produce a positive broker-derived risk.")
    if not math.isfinite(margin_per_lot) or margin_per_lot <= 0:
        raise ValueError("Broker metadata did not produce a valid margin estimate.")

    return {
        "symbol": symbol,
        "direction": side,
        "risk_ticks": risk_ticks,
        "risk_distance_price": float(risk_ticks * tick_decimal),
        "normalized_stop_loss": float(normalized_stop),
        "loss_per_lot": loss_per_lot,
        "margin_per_lot": margin_per_lot,
        "tick_size": tick_size,
        "tick_value_loss": tick_value_loss,
        "contract_size": contract_size,
        "volume_min": volume_min,
        "volume_max": volume_max,
        "volume_step": volume_step,
        "leverage": int(leverage_value),
        "account_currency": currency,
    }


def calculate_dynamic_volume(*, equity: float, free_margin: float, risk_budget_percent: float,
                             loss_per_lot: float, margin_per_lot: float, volume_min: float,
                             volume_max: float, volume_step: float, existing_risk: float = 0.0) -> dict[str, Any]:
    """Size from broker-derived loss/margin per lot; never infer leverage or contract values."""
    values = {
        "equity": equity, "free_margin": free_margin, "risk_budget_percent": risk_budget_percent,
        "loss_per_lot": loss_per_lot, "margin_per_lot": margin_per_lot, "volume_min": volume_min,
        "volume_max": volume_max, "volume_step": volume_step, "existing_risk": existing_risk,
    }
    numeric: dict[str, float] = {}
    for name, value in values.items():
        if isinstance(value, bool):
            raise ValueError(f"{name} must be a finite number.")
        try:
            converted = float(value)
        except (TypeError, ValueError, OverflowError):
            raise ValueError(f"{name} must be a finite number.")
        if not math.isfinite(converted):
            raise ValueError(f"{name} must be a finite number.")
        numeric[name] = converted

    equity = numeric["equity"]
    free_margin = numeric["free_margin"]
    risk_budget_percent = numeric["risk_budget_percent"]
    loss_per_lot = numeric["loss_per_lot"]
    margin_per_lot = numeric["margin_per_lot"]
    volume_min = numeric["volume_min"]
    volume_max = numeric["volume_max"]
    volume_step = numeric["volume_step"]
    existing_risk = numeric["existing_risk"]

    if equity <= 0 or free_margin < 0 or not 0 < risk_budget_percent <= 2:
        raise ValueError("Equity, free margin or risk budget is outside safe bounds.")
    if min(loss_per_lot, margin_per_lot, volume_min, volume_step) <= 0:
        raise ValueError("Broker loss, margin and volume metadata must be positive.")
    if volume_max < volume_min or existing_risk < 0:
        raise ValueError("Broker volume bounds or existing risk are invalid.")
    risk_cap = equity * risk_budget_percent / 100.0
    remaining_risk = max(0.0, risk_cap - existing_risk)
    # Broker free margin is already net of currently used margin; subtracting
    # existing margin again would double-count current exposure.
    remaining_margin = free_margin
    # Decimal step arithmetic prevents binary float noise from rounding a valid
    # broker volume down by one increment (e.g. 0.03 becoming 0.02).
    min_volume_decimal = Decimal(str(volume_min))
    max_volume_decimal = Decimal(str(volume_max))
    step_decimal = Decimal(str(volume_step))
    raw_decimal = min(
        Decimal(str(remaining_risk)) / Decimal(str(loss_per_lot)),
        Decimal(str(remaining_margin)) / Decimal(str(margin_per_lot)),
        max_volume_decimal,
    )
    max_steps = int(
        ((max_volume_decimal - min_volume_decimal) / step_decimal)
        .to_integral_value(rounding=ROUND_FLOOR)
    )
    steps = (
        min(int(((raw_decimal - min_volume_decimal) / step_decimal)
                .to_integral_value(rounding=ROUND_FLOOR)), max_steps)
        if raw_decimal >= min_volume_decimal else -1
    )
    volume = (
        float(min_volume_decimal + steps * step_decimal)
        if steps >= 0 else 0.0
    )
    approved = volume >= volume_min
    return {
        "approved": approved, "volume": volume if approved else 0.0,
        "risk_cap": round(risk_cap, 8), "remaining_risk": round(remaining_risk, 8),
        "remaining_margin": round(remaining_margin, 8),
        "estimated_risk": round(volume * loss_per_lot, 8),
        "estimated_margin": round(volume * margin_per_lot, 8),
        "reason": "SIZED_WITHIN_RISK_AND_MARGIN" if approved else "INSUFFICIENT_RISK_OR_MARGIN",
    }


def calculate_quick_trade_volume(*, equity: float, free_margin: float,
                                  risk_budget_percent: float, entry_price: float,
                                  stop_loss: float, direction: str, leverage: int, account_currency: str,
                                  instrument: dict[str, Any], existing_risk: float = 0.0) -> dict[str, Any]:
    broker_inputs = derive_broker_sizing_inputs(
        entry_price=entry_price,
        stop_loss=stop_loss,
        direction=direction,
        leverage=leverage,
        account_currency=account_currency,
        instrument=instrument,
    )
    sizing = calculate_dynamic_volume(
        equity=equity,
        free_margin=free_margin,
        risk_budget_percent=risk_budget_percent,
        loss_per_lot=broker_inputs["loss_per_lot"],
        margin_per_lot=broker_inputs["margin_per_lot"],
        volume_min=broker_inputs["volume_min"],
        volume_max=broker_inputs["volume_max"],
        volume_step=broker_inputs["volume_step"],
        existing_risk=existing_risk,
    )
    return {"sizing": sizing, "broker_inputs": broker_inputs}



def calculate_bridge_aware_volume(*, bridge_snapshot: dict[str, Any], symbol: str,
                                  direction: str, stop_loss: float,
                                  risk_budget_percent: float,
                                  existing_risk: float) -> dict[str, Any]:
    """Size a candidate only from a fresh, identity-matched MT5 account snapshot."""
    if not isinstance(bridge_snapshot, dict):
        raise ValueError("A broker bridge snapshot is required.")
    if bridge_snapshot.get("connected") is not True:
        raise ValueError("Broker bridge is disconnected or stale.")
    if bridge_snapshot.get("account_snapshot_usable") is not True:
        raise ValueError("Fresh broker account margin and leverage telemetry is required.")
    if bridge_snapshot.get("trading_allowed") is not True:
        raise ValueError("MT5 terminal or account trading permission is disabled.")

    canonical_symbol = str(symbol or "").upper()
    side = str(direction or "").upper()
    if canonical_symbol not in {"EURUSD", "XAUUSD"}:
        raise ValueError("Only EURUSD and XAUUSD are supported.")
    if side not in {"BUY", "SELL"}:
        raise ValueError("Direction must be BUY or SELL.")

    instrument = next(
        (item for item in bridge_snapshot.get("instruments", [])
         if isinstance(item, dict) and item.get("symbol") == canonical_symbol),
        None,
    )
    if instrument is None:
        raise ValueError(f"No broker instrument snapshot is available for {canonical_symbol}.")
    if instrument.get("quote_usable") is not True:
        raise ValueError(f"{canonical_symbol} quote is stale or unusable.")

    trade_mode = instrument.get("trade_mode")
    if isinstance(trade_mode, bool) or not isinstance(trade_mode, int):
        raise ValueError("Broker trade mode metadata is invalid.")
    allowed_modes = {1, 4} if side == "BUY" else {2, 4}
    if trade_mode not in allowed_modes:
        raise ValueError(f"Broker currently does not permit {side} orders on {canonical_symbol}.")

    entry_price = instrument.get("ask") if side == "BUY" else instrument.get("bid")
    result = calculate_quick_trade_volume(
        equity=bridge_snapshot.get("equity"),
        free_margin=bridge_snapshot.get("free_margin"),
        risk_budget_percent=risk_budget_percent,
        entry_price=entry_price,
        stop_loss=stop_loss,
        direction=side,
        leverage=bridge_snapshot.get("leverage"),
        account_currency=bridge_snapshot.get("account_currency"),
        instrument=instrument,
        existing_risk=existing_risk,
    )
    return {
        **result,
        "account_id": bridge_snapshot.get("account_id"),
        "broker": bridge_snapshot.get("broker"),
        "quote_time_msc": instrument.get("tick_time_msc"),
        "order_submission_enabled": False,
    }



def refresh_closing_quick_session_pnl(
    session_id: str, *, realised_pnl: float, floating_pnl: float,
    costs: float = 0.0, now: datetime | None = None,
) -> dict[str, Any]:
    """Refresh reconciled P/L for a CLOSING session without changing its state."""
    values = (realised_pnl, floating_pnl, costs)
    try:
        parsed = [float(value) for value in values]
    except (TypeError, ValueError, OverflowError):
        raise ValueError("Session P/L values must be finite numbers.")
    if any(isinstance(value, bool) or not math.isfinite(value) for value in parsed):
        raise ValueError("Session P/L values must be finite numbers.")
    realised, floating, charges = parsed
    if charges < 0:
        raise ValueError("Costs cannot be negative.")
    timestamp = _iso(now or _now())
    initialise_quick_session_schema()
    with get_connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM quick_trading_sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            raise ValueError("Quick Trading session was not found.")
        if row["status"] != "CLOSING":
            raise ValueError("Only a CLOSING Quick Trading session can refresh final P/L.")
        net = realised + floating - charges
        db.execute("""UPDATE quick_trading_sessions
            SET realised_pnl = ?, floating_pnl = ?, costs = ?, net_session_pnl = ?, updated_at = ?
            WHERE id = ? AND status = 'CLOSING'""",
            (realised, floating, charges, net, timestamp, session_id))
        updated = db.execute("SELECT * FROM quick_trading_sessions WHERE id = ?", (session_id,)).fetchone()
    return _session_dict(updated)

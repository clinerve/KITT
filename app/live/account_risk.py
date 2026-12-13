"""Account-wide MT5 risk controls shared by Quick and Long Trading.

Only authenticated, complete MT5 account/position/deal snapshots can produce an
entry decision. The module reserves unresolved OPEN commands across strategies
and tracks a persistent account-scoped equity high-water mark.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

from app.db.database import get_connection
from app.services.long_trading_risk import position_stop_risk_cash

ACCOUNT_RISK_UNIT_PERCENT = 0.25
MAX_DAILY_LOSS_R = 3.0
MAX_OPEN_RISK_R = 2.0
MAX_DRAWDOWN_PERCENT = 10.0
REQUIRED_AUDIT_HOURS = 2160
MAX_DEALS = 10_000


def _finite(value: Any, field: str, *, positive: bool = False) -> float:
    if isinstance(value, bool):
        raise ValueError(f"MT5 account risk {field} must be finite.")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError(f"MT5 account risk {field} must be finite.") from error
    if not math.isfinite(number) or (positive and number <= 0):
        raise ValueError(f"MT5 account risk {field} must be finite and valid.")
    return number


def initialise_account_risk_schema(connection=None) -> None:
    if connection is not None:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS mt5_account_risk_state (
                profile_id TEXT NOT NULL,
                broker TEXT NOT NULL,
                account_id TEXT NOT NULL,
                server_name TEXT NOT NULL,
                peak_equity REAL NOT NULL CHECK(peak_equity > 0),
                first_seen_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(profile_id, broker, account_id, server_name)
            )
        """)
        return
    with get_connection() as db:
        initialise_account_risk_schema(db)


def _validate_complete_evidence(bridge: dict[str, Any], history: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], datetime]:
    if not isinstance(bridge, dict) or not isinstance(history, dict):
        raise ValueError("A verified MT5 account snapshot and complete broker history are required.")
    if (
        bridge.get("connected") is not True
        or bridge.get("authenticated") is not True
        or bridge.get("account_snapshot_usable") is not True
        or bridge.get("positions_truncated") is not False
        or bridge.get("positions_snapshot_present") is not True
    ):
        raise ValueError("Account-wide risk requires a fresh authenticated MT5 account and complete position snapshot.")
    last_seen_at = bridge.get("last_seen_at")
    if not isinstance(last_seen_at, str) or not last_seen_at.strip():
        raise ValueError("Account-wide risk requires a timestamped MT5 account snapshot.")
    try:
        heartbeat_time = datetime.fromisoformat(last_seen_at.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("MT5 account snapshot timestamp is invalid.") from error
    if heartbeat_time.tzinfo is None:
        raise ValueError("MT5 account snapshot timestamp must include a timezone.")
    if history.get("connected") is not True:
        raise ValueError("Account-wide risk requires authenticated MT5 deal history.")
    for source, record in (("bridge", bridge), ("history", history)):
        if (
            record.get("deal_history_truncated") is not False
            or record.get("deal_history_audit_truncated") is not False
            or isinstance(record.get("deal_history_audit_lookback_hours"), bool)
            or int(record.get("deal_history_audit_lookback_hours") or 0) < REQUIRED_AUDIT_HOURS
        ):
            raise ValueError(f"Account-wide risk is blocked because MT5 {source} deal history is incomplete.")
    positions = bridge.get("positions")
    deals = history.get("deals")
    if not isinstance(positions, list) or not isinstance(deals, list):
        raise ValueError("MT5 account positions or deal history are malformed.")
    count = history.get("deal_count")
    if isinstance(count, bool) or not isinstance(count, int) or count < 0 or count > MAX_DEALS or count != len(deals):
        raise ValueError("MT5 deal history is incomplete or exceeds the supported reconciliation window.")
    if len({str(item.get("ticket") or "") for item in deals if isinstance(item, dict)}) != len(deals):
        raise ValueError("MT5 deal history contains malformed or duplicate deal tickets.")
    if len({str(item.get("ticket") or "") for item in positions if isinstance(item, dict)}) != len(positions):
        raise ValueError("MT5 position snapshot contains malformed or duplicate position tickets.")
    return positions, deals, heartbeat_time


def evaluate_account_wide_risk(
    profile_id: str,
    bridge: dict[str, Any],
    history: dict[str, Any],
    *,
    candidate_risk_cash: float = 0.0,
    connection=None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Calculate account-level daily loss, drawdown and all-strategy stop exposure.

    R is fixed at 0.25% of current equity. This stable account-wide unit prevents
    Quick and Long settings from changing the meaning of the daily loss limit.
    """
    if not isinstance(profile_id, str) or not profile_id.strip():
        raise ValueError("A broker profile is required for account-wide risk.")
    candidate = _finite(candidate_risk_cash, "candidate risk")
    if candidate < 0:
        raise ValueError("Candidate risk cannot be negative.")
    positions, deals, heartbeat_time = _validate_complete_evidence(bridge, history)

    broker = str(bridge.get("broker") or "").upper()
    account_id = str(bridge.get("account_id") or "")
    server = str(bridge.get("server") or "").strip()
    if broker not in {"HEADWAY", "EXNESS"} or not account_id or not server:
        raise ValueError("Account-wide risk requires a complete broker/account/server identity.")
    equity = _finite(bridge.get("equity"), "equity", positive=True)
    balance = _finite(bridge.get("balance"), "balance", positive=True)
    instruments = bridge.get("instruments")
    if not isinstance(instruments, list):
        raise ValueError("MT5 instrument specifications are required to calculate account exposure.")
    specs = {
        str(item.get("symbol") or ""): item
        for item in instruments if isinstance(item, dict)
    }
    if not specs:
        raise ValueError("MT5 instrument specifications are unavailable.")

    open_risk_cash = 0.0
    floating_pnl = 0.0
    for position in positions:
        if not isinstance(position, dict):
            raise ValueError("MT5 position snapshot contains a malformed position.")
        symbol = str(position.get("symbol") or "")
        spec = specs.get(symbol)
        if spec is None:
            raise ValueError(f"MT5 contract metadata is missing for open {symbol or 'unknown-symbol'} exposure.")
        try:
            direction = str(position.get("direction") or "").upper()
            current_price = _finite(position.get("price_current"), "position current price", positive=True)
            stop_price = _finite(position.get("stop_loss"), "position protective stop", positive=True)
            tick_size = _finite(spec.get("trade_tick_size"), "instrument tick size", positive=True)
            if direction not in {"BUY", "SELL"}:
                raise ValueError("Open position direction is invalid.")
            if (direction == "BUY" and stop_price >= current_price) or (
                direction == "SELL" and stop_price <= current_price
            ):
                raise ValueError("Open position stop is on the wrong side of the current market.")
            if abs(round(stop_price / tick_size) * tick_size - stop_price) > tick_size * 0.01:
                raise ValueError("Open position stop is not aligned to the broker tick size.")
            open_risk_cash += position_stop_risk_cash(position, spec)
            floating_pnl += _finite(position.get("profit"), "floating profit") + _finite(
                position.get("swap"), "floating swap"
            )
        except ValueError as error:
            raise ValueError(
                f"Account-wide risk cannot be verified: every open position needs a valid protective stop and MT5 tick values ({symbol})."
            ) from error
    if not math.isfinite(open_risk_cash) or not math.isfinite(floating_pnl):
        raise ValueError("MT5 open-position risk or floating P/L is non-finite.")

    instant = now or datetime.now(timezone.utc)
    if instant.tzinfo is None:
        raise ValueError("Account-wide risk timestamps must include a timezone.")
    day_start_msc = int(instant.astimezone(timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0
    ).timestamp() * 1000)
    realised_today = 0.0
    for deal in deals:
        if not isinstance(deal, dict):
            raise ValueError("MT5 deal history contains a malformed deal.")
        timestamp = deal.get("time_msc")
        if isinstance(timestamp, bool) or not isinstance(timestamp, int) or timestamp <= 0:
            raise ValueError("MT5 deal history contains an invalid timestamp.")
        if timestamp < day_start_msc:
            continue
        realised_today += sum(
            _finite(deal.get(field, 0.0), f"deal {field}")
            for field in ("profit", "commission", "swap", "fee")
        )
    if not math.isfinite(realised_today):
        raise ValueError("MT5 realised daily P/L is non-finite.")

    # Current floating P/L is included in the daily guard, matching account-level
    # equity drawdown rules even when a position was opened before today's session.
    daily_net_pnl = realised_today + floating_pnl
    risk_unit_cash = equity * ACCOUNT_RISK_UNIT_PERCENT / 100.0
    daily_loss_r = max(0.0, -daily_net_pnl) / risk_unit_cash
    max_open_risk_cash = risk_unit_cash * MAX_OPEN_RISK_R

    def evaluate(db) -> dict[str, Any]:
        initialise_account_risk_schema(db)
        key = (profile_id, broker, account_id, server.casefold())
        timestamp = instant.astimezone(timezone.utc).isoformat()
        state = db.execute("""
            SELECT peak_equity FROM mt5_account_risk_state
            WHERE profile_id=? AND broker=? AND account_id=? AND server_name=?
        """, key).fetchone()
        prior_peak = float(state["peak_equity"]) if state else equity
        peak_equity = max(prior_peak, equity)
        drawdown_percent = max(0.0, (peak_equity - equity) / peak_equity * 100.0)
        if state is None:
            db.execute("""
                INSERT INTO mt5_account_risk_state
                    (profile_id,broker,account_id,server_name,peak_equity,first_seen_at,updated_at)
                VALUES (?,?,?,?,?,?,?)
            """, (*key, peak_equity, timestamp, timestamp))
        else:
            db.execute("""
                UPDATE mt5_account_risk_state SET peak_equity=?,updated_at=?
                WHERE profile_id=? AND broker=? AND account_id=? AND server_name=?
            """, (peak_equity, timestamp, *key))

        table = db.execute("""
            SELECT 1 FROM sqlite_master
            WHERE type='table' AND name='mt5_execution_commands'
        """).fetchone()
        if table is None:
            raise ValueError("Execution command reservations are unavailable; account exposure cannot be reconciled.")
        pending_rows = db.execute("""
            SELECT risk_cash, estimated_margin, state, command_id
            FROM mt5_execution_commands
            WHERE profile_id=? AND broker=? AND account_id=?
              AND lower(server_name)=lower(?) AND command_type='OPEN'
              AND (
                  state IN ('DELIVERED','ACCEPTED','UNKNOWN')
                  OR (state='QUEUED' AND expires_at>?)
                  OR (state='EXECUTED' AND updated_at>?)
              )
        """, (
            profile_id, broker, account_id, server, timestamp,
            heartbeat_time.astimezone(timezone.utc).isoformat(),
        )).fetchall()
        pending_risk_cash = 0.0
        for row in pending_rows:
            reserved = _finite(row["risk_cash"], "pending command risk", positive=True)
            pending_risk_cash += reserved
        if not math.isfinite(pending_risk_cash):
            raise ValueError("Pending MT5 command risk reservations are invalid.")

        current_open_risk = open_risk_cash + pending_risk_cash
        projected_open_risk = current_open_risk + candidate
        blockers = []
        if daily_loss_r >= MAX_DAILY_LOSS_R:
            blockers.append("DAILY_LOSS_LIMIT_REACHED")
        if drawdown_percent >= MAX_DRAWDOWN_PERCENT:
            blockers.append("MAX_EQUITY_DRAWDOWN_REACHED")
        if projected_open_risk > max_open_risk_cash + max(1e-8, max_open_risk_cash * 1e-9):
            blockers.append("ACCOUNT_WIDE_OPEN_RISK_LIMIT_EXCEEDED")
        return {
            "status": "blocked" if blockers else "ready",
            "account_identity": {
                "broker": broker, "account_id": account_id, "server": server,
            },
            "balance": round(balance, 2),
            "equity": round(equity, 2),
            "peak_equity": round(peak_equity, 2),
            "drawdown_percent": round(drawdown_percent, 4),
            "max_drawdown_percent": MAX_DRAWDOWN_PERCENT,
            "realised_pnl_today": round(realised_today, 2),
            "floating_pnl": round(floating_pnl, 2),
            "daily_net_pnl": round(daily_net_pnl, 2),
            "daily_loss_r": round(daily_loss_r, 4),
            "daily_loss_limit_r": MAX_DAILY_LOSS_R,
            "risk_unit_cash": round(risk_unit_cash, 2),
            "open_position_stop_risk_cash": round(open_risk_cash, 2),
            "pending_entry_risk_cash": round(pending_risk_cash, 2),
            "candidate_entry_risk_cash": round(candidate, 2),
            "projected_open_risk_cash": round(projected_open_risk, 2),
            "open_risk_r": round(current_open_risk / risk_unit_cash, 4),
            "projected_open_risk_r": round(projected_open_risk / risk_unit_cash, 4),
            "open_risk_limit_r": MAX_OPEN_RISK_R,
            "open_position_count": len(positions),
            "pending_entry_count": len(pending_rows),
            "deal_history_count": len(deals),
            "deal_history_audit_lookback_hours": REQUIRED_AUDIT_HOURS,
            "peak_tracking_scope": "since_first_verified_KITT_account_snapshot",
            "daily_pnl_basis": "UTC_day_realised_deals_plus_current_floating_pnl",
            "risk_unit_percent": ACCOUNT_RISK_UNIT_PERCENT,
            "new_positions_allowed": not blockers,
            "blockers": blockers,
            "order_submission_enabled": False,
        }

    if connection is not None:
        return evaluate(connection)
    with get_connection() as db:
        return evaluate(db)

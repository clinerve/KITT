"""Broker-aware market session classification and safe close/reopen policy.

The weekly FX schedule is a fallback estimate. MT5 symbol-session metadata
provides the broker's recurring weekly schedule, not unscheduled holiday or
halt overrides. Fresh quote evidence remains a separate recovery requirement.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
import json

from app.db.database import get_connection

SUPPORTED_SYMBOLS = {"EURUSD", "XAUUSD"}
NEW_YORK = ZoneInfo("America/New_York")
WEEKLY_OPEN = time(17, 0)
WEEKLY_CLOSE = time(17, 0)
DEFAULT_PRE_CLOSE_MINUTES = 30
DEFAULT_REOPEN_BUFFER_MINUTES = 5


def get_market_session(
    symbol: str,
    *,
    now: datetime | None = None,
    broker_session_open: bool | None = None,
    pre_close_minutes: int = DEFAULT_PRE_CLOSE_MINUTES,
    reopen_buffer_minutes: int = DEFAULT_REOPEN_BUFFER_MINUTES,
) -> dict:
    """Classify weekly FX session in New York time; accept broker override.

    MT5 recurring weekly symbol-session metadata should be passed as
    broker_session_open when available. It does not establish that a holiday or
    unscheduled halt has not overridden the schedule. Without it, the returned
    schedule is explicitly marked estimated.
    """
    canonical = str(symbol or "").strip().upper()
    if canonical not in SUPPORTED_SYMBOLS:
        raise ValueError("Unsupported instrument.")
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("Session clock must be timezone-aware.")
    current = current.astimezone(timezone.utc)
    local = current.astimezone(NEW_YORK)
    pre_close = max(0, min(int(pre_close_minutes), 240))
    reopen_buffer = max(0, min(int(reopen_buffer_minutes), 60))

    # Broker session information is authoritative, including holiday closures.
    if broker_session_open is False:
        return {
            "symbol": canonical, "state": "CLOSED",
            "reason": "BROKER_SCHEDULED_CLOSED",
            "schedule_source": "BROKER_SCHEDULE",
            "schedule_warning": "Recurring MT5 weekly schedule only; holidays and unscheduled halts require fresh quote and terminal evidence.",
            "checked_at": current.isoformat(),
            "timezone": "America/New_York",
            "new_positions_allowed": False,
            "existing_positions_policy": "PRESERVE_AND_RECONCILE",
            "resume_requires": ["fresh_quotes", "position_reconciliation", "valid_candles"],
        }
    weekday = local.weekday()  # Monday=0, Sunday=6
    local_clock = local.timetz().replace(tzinfo=None)
    state, reason = "OPEN", "SCHEDULED_SESSION_OPEN"
    next_transition = None

    if weekday == 5 or (weekday == 6 and local_clock < WEEKLY_OPEN) or (
        weekday == 4 and local_clock >= WEEKLY_CLOSE
    ):
        state, reason = "CLOSED", "WEEKEND_CLOSURE"
    elif weekday == 4:
        close_dt = datetime.combine(local.date(), WEEKLY_CLOSE, tzinfo=NEW_YORK)
        if close_dt - local <= timedelta(minutes=pre_close):
            state, reason = "PRE_CLOSE", "APPROACHING_WEEKEND_CLOSE"
            next_transition = close_dt
    elif weekday == 6 and local_clock >= WEEKLY_OPEN:
        open_dt = datetime.combine(local.date(), WEEKLY_OPEN, tzinfo=NEW_YORK)
        if local - open_dt < timedelta(minutes=reopen_buffer):
            state, reason = "REOPENING", "WEEKLY_REOPEN_WARMUP"
            next_transition = open_dt + timedelta(minutes=reopen_buffer)

    if state == "CLOSED":
        # Find the next Sunday 17:00 New York opening, DST-aware.
        days_until_sunday = (6 - weekday) % 7
        if days_until_sunday == 0 and weekday != 6:
            days_until_sunday = 7
        next_open_date = local.date() + timedelta(days=days_until_sunday)
        next_transition = datetime.combine(next_open_date, WEEKLY_OPEN, tzinfo=NEW_YORK)
    elif state == "OPEN" and weekday not in {4, 5, 6}:
        days_until_friday = 4 - weekday
        close_date = local.date() + timedelta(days=days_until_friday)
        next_transition = datetime.combine(close_date, WEEKLY_CLOSE, tzinfo=NEW_YORK)

    if broker_session_open is True:
        # Trust the broker's current open/closed decision, but retain the
        # conservative FX pre-close and reopening warm-up windows.
        if state == "CLOSED":
            state, reason, next_transition = "OPEN", "BROKER_SCHEDULED_OPEN", None
        elif state == "OPEN":
            reason = "BROKER_SCHEDULED_OPEN"
        schedule_source = (
            "BROKER_SCHEDULE_WITH_ESTIMATED_TRANSITION"
            if state in {"PRE_CLOSE", "REOPENING"}
            else "BROKER_SCHEDULE"
        )
        schedule_warning = (
            "MT5 confirms the recurring session is open. PRE_CLOSE/REOPENING buffers use the New York FX baseline; fresh quotes and candles remain mandatory."
            if state in {"PRE_CLOSE", "REOPENING"}
            else "Recurring MT5 weekly schedule only; holidays and unscheduled halts still require fresh quote evidence."
        )
    else:
        schedule_source = "WEEKLY_FX_BASELINE_ESTIMATE"
        schedule_warning = (
            "Fallback weekly schedule only; broker-specific daily breaks and holidays "
            "require authoritative MT5 symbol-session data."
        )

    new_positions_allowed = state == "OPEN"
    return {
        "symbol": canonical,
        "state": state,
        "reason": reason,
        "schedule_source": schedule_source,
        "checked_at": current.isoformat(),
        "timezone": "America/New_York",
        "broker_override_available": broker_session_open is not None,
        "new_positions_allowed": new_positions_allowed,
        "existing_positions_policy": (
            "NORMAL_RISK_MANAGEMENT" if state == "OPEN"
            else "PRESERVE_AND_RECONCILE"
        ),
        "next_transition_at": next_transition.astimezone(timezone.utc).isoformat() if next_transition else None,
        "resume_requires": (
            ["fresh_quotes", "position_reconciliation", "valid_candles"]
            if state in {"CLOSED", "PRE_CLOSE", "REOPENING"} else []
        ),
        "schedule_warning": schedule_warning,
    }


def get_market_session_from_bridge(
    symbol: str,
    bridge_snapshot: dict,
    *,
    now: datetime | None = None,
) -> dict:
    """Resolve one symbol's session from authenticated MT5 evidence.

    Missing/stale broker evidence fails closed. Legacy bridge clients retain
    the explicitly estimated weekly fallback only when they do not send the
    independent market_sessions field at all.
    """
    canonical = str(symbol or "").strip().upper()
    if canonical not in SUPPORTED_SYMBOLS:
        raise ValueError("Unsupported instrument.")
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("Session clock must be timezone-aware.")
    if not isinstance(bridge_snapshot, dict) or bridge_snapshot.get("connected") is not True or bridge_snapshot.get("authenticated") is not True:
        session = get_market_session(canonical, now=current)
        session.update(
            state="DISCONNECTED", reason="MT5_CONNECTION_NOT_VERIFIED",
            schedule_source="NONE", new_positions_allowed=False,
            existing_positions_policy="PRESERVE_AND_RECONCILE",
        )
        return session

    sessions = bridge_snapshot.get("market_sessions")
    telemetry_present = bridge_snapshot.get("market_session_telemetry_present") is True
    if telemetry_present and not sessions:
        session = get_market_session(canonical, now=current)
        session.update(
            state="UNKNOWN", reason="MT5_SESSION_TELEMETRY_MISSING",
            schedule_source="MT5_SYMBOL_SESSIONS_MISSING",
            new_positions_allowed=False,
            existing_positions_policy="PRESERVE_AND_RECONCILE",
        )
        return session
    if sessions is None or sessions == []:
        # Older EAs may still provide an authenticated session value alongside
        # a live quote. Without that explicit evidence, never substitute the
        # generic New York FX estimate for the broker's actual daily schedule.
        instrument = next(
            (item for item in bridge_snapshot.get("instruments", [])
             if item.get("symbol") == canonical), {},
        )
        known = instrument.get("trade_session_known") is True
        value = instrument.get("trade_session_open") if known else None
        if known and isinstance(value, bool):
            return get_market_session(canonical, now=current, broker_session_open=value)
        session = get_market_session(canonical, now=current)
        session.update(
            state="UNKNOWN", reason="MT5_BROKER_SESSION_EVIDENCE_UNAVAILABLE",
            schedule_source="NONE",
            new_positions_allowed=False,
            existing_positions_policy="PRESERVE_AND_RECONCILE",
        )
        return session

    snapshot = next(
        (item for item in sessions if isinstance(item, dict) and item.get("symbol") == canonical),
        None,
    )
    if snapshot is None or snapshot.get("schedule_known") is not True:
        session = get_market_session(canonical, now=current)
        session.update(
            state="UNKNOWN", reason="MT5_SYMBOL_SESSION_UNKNOWN",
            schedule_source="MT5_SYMBOL_SESSIONS_UNAVAILABLE",
            new_positions_allowed=False,
            existing_positions_policy="PRESERVE_AND_RECONCILE",
        )
        return session

    server_time_msc = snapshot.get("server_time_msc")
    if isinstance(server_time_msc, bool) or not isinstance(server_time_msc, int) or server_time_msc <= 0:
        session = get_market_session(canonical, now=current)
        session.update(
            state="UNKNOWN", reason="MT5_SERVER_CLOCK_INVALID",
            schedule_source="MT5_SYMBOL_SESSIONS_INVALID",
            new_positions_allowed=False,
            existing_positions_policy="PRESERVE_AND_RECONCILE",
        )
        return session
    broker_now = datetime.fromtimestamp(server_time_msc / 1000.0, tz=timezone.utc)
    broker_clock_age = (current.astimezone(timezone.utc) - broker_now).total_seconds()
    if broker_clock_age < -60 or broker_clock_age > 180:
        session = get_market_session(canonical, now=current)
        session.update(
            state="UNKNOWN", reason="MT5_SERVER_CLOCK_STALE",
            schedule_source="MT5_SYMBOL_SESSIONS_STALE",
            new_positions_allowed=False,
            existing_positions_policy="PRESERVE_AND_RECONCILE",
        )
        return session

    symbol_trade_mode = snapshot.get("symbol_trade_mode")
    if isinstance(symbol_trade_mode, bool) or not isinstance(symbol_trade_mode, int) or symbol_trade_mode not in {0, 1, 2, 3, 4}:
        session = get_market_session(canonical, now=broker_now)
        session.update(
            state="UNKNOWN", reason="MT5_SYMBOL_TRADE_MODE_UNKNOWN",
            schedule_source="MT5_SYMBOL_SESSIONS_INCOMPLETE",
            new_positions_allowed=False,
            existing_positions_policy="PRESERVE_AND_RECONCILE",
        )
        return session
    if symbol_trade_mode == 0:
        session = get_market_session(canonical, now=broker_now)
        session.update(
            state="UNKNOWN", reason="BROKER_SYMBOL_TRADING_DISABLED",
            schedule_source="MT5_SYMBOL_SESSIONS",
            new_positions_allowed=False,
            existing_positions_policy="PRESERVE_AND_RECONCILE",
        )
        return session

    is_open = snapshot.get("session_open")
    if not isinstance(is_open, bool):
        session = get_market_session(canonical, now=broker_now)
        session.update(
            state="UNKNOWN", reason="MT5_SESSION_VALUE_INVALID",
            schedule_source="MT5_SYMBOL_SESSIONS_INVALID",
            new_positions_allowed=False,
            existing_positions_policy="PRESERVE_AND_RECONCILE",
        )
        return session

    if is_open:
        session = get_market_session(canonical, now=broker_now, broker_session_open=True)
        session.update(reason="BROKER_SYMBOL_SESSION_OPEN", schedule_source="MT5_SYMBOL_SESSIONS")
    else:
        baseline = get_market_session(canonical, now=broker_now)
        is_weekend = baseline.get("reason") == "WEEKEND_CLOSURE"
        estimated_state = baseline.get("state")
        if is_weekend:
            closed_state, closed_reason = "WEEKEND_CLOSED", "BROKER_WEEKLY_SESSION_CLOSED"
        elif estimated_state == "PRE_CLOSE":
            closed_state, closed_reason = "PRE_CLOSE", "BROKER_SESSION_PRE_CLOSE"
        elif estimated_state == "REOPENING":
            closed_state, closed_reason = "REOPENING", "BROKER_SESSION_REOPENING"
        else:
            closed_state, closed_reason = "DAILY_BREAK", "BROKER_SYMBOL_SESSION_BREAK"
        session = baseline
        session.update(
            state=closed_state,
            reason=closed_reason,
            schedule_source="MT5_SYMBOL_SESSIONS",
            new_positions_allowed=False,
            existing_positions_policy="PRESERVE_AND_RECONCILE",
            resume_requires=["fresh_quotes", "position_reconciliation", "valid_candles"],
        )
    session["broker_symbol"] = snapshot.get("broker_symbol")
    session["broker_server_time_msc"] = server_time_msc
    return session


def build_market_session_policy(
    session: dict,
    *,
    quotes_fresh: bool,
    positions_reconciled: bool,
    candles_fresh: bool = True,
) -> dict:
    """Keep session, quote, candle and reconciliation evidence as separate gates."""
    state = str(session.get("state") or "UNKNOWN").upper()
    allow_new = state == "OPEN" and quotes_fresh and positions_reconciled and candles_fresh
    normal_closed_states = {
        "CLOSED", "DAILY_BREAK", "WEEKEND_CLOSED", "HOLIDAY_CLOSED",
    }
    normal_no_entry_states = normal_closed_states | {"PRE_CLOSE", "REOPENING"}
    if state == "OPEN":
        market_status = "MARKET_OPEN"
        feed_health = "HEALTHY" if quotes_fresh and candles_fresh else "STALE_OR_INCOMPLETE"
        updates_expected = True
    elif state in normal_closed_states:
        market_status = "MARKET_CLOSED"
        feed_health = "UPDATES_NOT_EXPECTED"
        updates_expected = False
    elif state == "PRE_CLOSE":
        market_status = "MARKET_PRE_CLOSE"
        feed_health = "MONITORING"
        updates_expected = True
    elif state == "REOPENING":
        market_status = "MARKET_REOPENING"
        feed_health = "RECOVERY_PENDING"
        updates_expected = True
    elif state == "DISCONNECTED":
        market_status = "MT5_DISCONNECTED"
        feed_health = "CONNECTION_FAILURE"
        updates_expected = False
    else:
        market_status = "MARKET_STATE_UNKNOWN"
        feed_health = "UNVERIFIED"
        updates_expected = False

    blockers = [
        reason for condition, reason in (
            (not quotes_fresh and state == "OPEN", "FRESH_QUOTES_REQUIRED"),
            (not candles_fresh and state == "OPEN", "FRESH_CANDLES_REQUIRED"),
            (not positions_reconciled, "POSITION_RECONCILIATION_REQUIRED"),
            (state != "OPEN", "MARKET_NOT_OPEN"),
            (state == "DISCONNECTED", "MT5_CONNECTION_REQUIRED"),
            (state == "UNKNOWN", "MT5_SESSION_STATE_UNVERIFIED"),
        ) if condition
    ]
    return {
        "market_state": state,
        "market_status": market_status,
        "feed_health": feed_health,
        "market_updates_expected": updates_expected,
        "allow_new_positions": allow_new,
        "allow_live_scanning": allow_new,
        "existing_positions_policy": session.get(
            "existing_positions_policy", "PRESERVE_AND_RECONCILE"
        ),
        "treat_stale_quotes_as_market_closed": state in normal_closed_states,
        "resume_ready": allow_new,
        "candles_fresh": candles_fresh,
        "resume_blockers": blockers,
        "order_submission_enabled": False,
    }



def initialise_market_session_schema() -> None:
    """Persist latest session state and append only real transitions."""
    with get_connection() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS market_session_state (
                symbol TEXT PRIMARY KEY, state TEXT NOT NULL, reason TEXT NOT NULL,
                schedule_source TEXT NOT NULL, checked_at TEXT NOT NULL,
                payload_json TEXT NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS market_session_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL,
                previous_state TEXT, current_state TEXT NOT NULL, reason TEXT NOT NULL,
                occurred_at TEXT NOT NULL, payload_json TEXT NOT NULL
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_market_session_events_symbol_time
            ON market_session_events(symbol, occurred_at DESC)
        """)


def record_market_recovery_evidence(
    profile_id: str, symbol: str, evidence: dict,
) -> dict:
    """Persist per-profile, per-symbol recovery evidence from one signed heartbeat."""
    profile = str(profile_id or "").strip()
    canonical = str(symbol or "").strip().upper()
    if not profile or len(profile) > 120 or canonical not in SUPPORTED_SYMBOLS:
        raise ValueError("A valid profile and supported instrument are required.")
    if not isinstance(evidence, dict):
        raise ValueError("Market recovery evidence must be an object.")
    checked_at = str(evidence.get("checked_at") or datetime.now(timezone.utc).isoformat())
    initialise_market_session_schema()
    payload = json.dumps(evidence, sort_keys=True, default=str)
    with get_connection() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS market_recovery_evidence (
                profile_id TEXT NOT NULL, symbol TEXT NOT NULL,
                checked_at TEXT NOT NULL, payload_json TEXT NOT NULL,
                PRIMARY KEY(profile_id, symbol)
            )
        """)
        db.execute("""
            INSERT INTO market_recovery_evidence(profile_id,symbol,checked_at,payload_json)
            VALUES(?,?,?,?)
            ON CONFLICT(profile_id,symbol) DO UPDATE SET
                checked_at=excluded.checked_at,payload_json=excluded.payload_json
        """, (profile, canonical, checked_at, payload))
    return {"profile_id": profile, "symbol": canonical, "checked_at": checked_at, "persisted": True}


def get_market_recovery_evidence(profile_id: str, symbol: str | None = None) -> dict:
    """Read the last persisted recovery evidence without treating absence as ready."""
    profile = str(profile_id or "").strip()
    if not profile:
        raise ValueError("A profile is required.")
    initialise_market_session_schema()
    with get_connection() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS market_recovery_evidence (
                profile_id TEXT NOT NULL, symbol TEXT NOT NULL,
                checked_at TEXT NOT NULL, payload_json TEXT NOT NULL,
                PRIMARY KEY(profile_id, symbol)
            )
        """)
        rows = db.execute(
            "SELECT * FROM market_recovery_evidence WHERE profile_id=? AND symbol=?"
            if symbol else "SELECT * FROM market_recovery_evidence WHERE profile_id=? ORDER BY symbol",
            (profile, str(symbol).strip().upper()) if symbol else (profile,),
        ).fetchall()
    items = []
    for row in rows:
        try:
            payload = json.loads(row["payload_json"])
        except (TypeError, json.JSONDecodeError):
            payload = {}
        items.append({
            "profile_id": row["profile_id"], "symbol": row["symbol"],
            "checked_at": row["checked_at"], "evidence": payload,
        })
    return {"items": items, "count": len(items)}


def record_market_session_state(session: dict) -> dict:
    """Persist current state and record transitions without poll-noise duplicates."""
    symbol = str(session.get("symbol") or "").upper()
    state = str(session.get("state") or "").upper()
    reason = str(session.get("reason") or "UNKNOWN")
    checked_at = str(session.get("checked_at") or datetime.now(timezone.utc).isoformat())
    if symbol not in SUPPORTED_SYMBOLS or state not in {
        "OPEN", "PRE_CLOSE", "CLOSED", "REOPENING",
        "DAILY_BREAK", "WEEKEND_CLOSED", "HOLIDAY_CLOSED", "DISCONNECTED", "UNKNOWN",
    }:
        raise ValueError("Invalid market session state.")
    initialise_market_session_schema()
    payload = json.dumps(session, sort_keys=True, default=str)
    with get_connection() as db:
        previous = db.execute(
            "SELECT state, reason FROM market_session_state WHERE symbol = ?", (symbol,)
        ).fetchone()
        previous_state = previous["state"] if previous else None
        db.execute("""
            INSERT INTO market_session_state
                (symbol, state, reason, schedule_source, checked_at, payload_json)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol) DO UPDATE SET
                state=excluded.state, reason=excluded.reason,
                schedule_source=excluded.schedule_source,
                checked_at=excluded.checked_at, payload_json=excluded.payload_json
        """, (symbol, state, reason, str(session.get("schedule_source") or "UNKNOWN"), checked_at, payload))
        if previous_state != state or (previous and previous["reason"] != reason):
            db.execute("""
                INSERT INTO market_session_events
                    (symbol, previous_state, current_state, reason, occurred_at, payload_json)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (symbol, previous_state, state, reason, checked_at, payload))
    return {"symbol": symbol, "state": state, "reason": reason, "persisted": True}


def get_market_session_state(symbol: str | None = None) -> dict:
    """Return persisted state; absence never implies the market is open."""
    initialise_market_session_schema()
    with get_connection() as db:
        rows = db.execute(
            "SELECT * FROM market_session_state WHERE symbol = ? ORDER BY symbol"
            if symbol else "SELECT * FROM market_session_state ORDER BY symbol",
            (symbol.strip().upper(),) if symbol else (),
        ).fetchall()
    items = []
    for row in rows:
        try:
            payload = json.loads(row["payload_json"])
        except (TypeError, json.JSONDecodeError):
            payload = {}
        items.append({
            "symbol": row["symbol"], "state": row["state"], "reason": row["reason"],
            "schedule_source": row["schedule_source"], "checked_at": row["checked_at"],
            "session": payload,
        })
    return {"items": items, "count": len(items)}

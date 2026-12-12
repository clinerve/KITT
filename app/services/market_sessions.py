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
    return {
        "market_state": state,
        "allow_new_positions": allow_new,
        "allow_live_scanning": allow_new,
        "existing_positions_policy": session.get(
            "existing_positions_policy", "PRESERVE_AND_RECONCILE"
        ),
        "treat_stale_quotes_as_market_closed": state in {"CLOSED", "PRE_CLOSE", "REOPENING"},
        "resume_ready": allow_new,
        "candles_fresh": candles_fresh,
        "resume_blockers": [
            reason for condition, reason in (
                (not quotes_fresh, "FRESH_QUOTES_REQUIRED"),
                (not candles_fresh, "FRESH_CANDLES_REQUIRED"),
                (not positions_reconciled, "POSITION_RECONCILIATION_REQUIRED"),
                (state != "OPEN", "MARKET_NOT_OPEN"),
            ) if condition
        ],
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
    if symbol not in SUPPORTED_SYMBOLS or state not in {"OPEN", "PRE_CLOSE", "CLOSED", "REOPENING"}:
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

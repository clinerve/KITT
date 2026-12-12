"""Broker-aware market session classification and safe close/reopen policy.

The weekly FX schedule is a fallback estimate, not a substitute for broker
symbol-session data. A broker-reported session state always takes precedence.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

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

    MT5 symbol-session metadata should be passed as broker_session_open when
    available. Without it, the returned schedule is explicitly marked estimated.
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
            "reason": "BROKER_REPORTED_CLOSED",
            "schedule_source": "BROKER",
            "checked_at": current.isoformat(),
            "timezone": "America/New_York",
            "new_positions_allowed": False,
            "existing_positions_policy": "PRESERVE_AND_RECONCILE",
            "resume_requires": ["fresh_quotes", "position_reconciliation", "valid_candles"],
        }
    if broker_session_open is True:
        return {
            "symbol": canonical, "state": "OPEN",
            "reason": "BROKER_REPORTED_OPEN",
            "schedule_source": "BROKER",
            "checked_at": current.isoformat(),
            "timezone": "America/New_York",
            "new_positions_allowed": True,
            "existing_positions_policy": "NORMAL_RISK_MANAGEMENT",
            "resume_requires": [],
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

    new_positions_allowed = state == "OPEN"
    return {
        "symbol": canonical,
        "state": state,
        "reason": reason,
        "schedule_source": "WEEKLY_FX_BASELINE_ESTIMATE",
        "checked_at": current.isoformat(),
        "timezone": "America/New_York",
        "broker_override_available": False,
        "new_positions_allowed": new_positions_allowed,
        "existing_positions_policy": (
            "NORMAL_RISK_MANAGEMENT" if state == "OPEN"
            else "PRESERVE_AND_RECONCILE"
        ),
        "next_transition_at": next_transition.astimezone(timezone.utc).isoformat() if next_transition else None,
        "resume_requires": (
            ["fresh_quotes", "position_reconciliation", "valid_candles"]
            if state in {"CLOSED", "REOPENING"} else []
        ),
        "schedule_warning": (
            "Fallback weekly schedule only; broker-specific daily breaks and holidays "
            "require authoritative MT5 symbol-session data."
        ),
    }


def build_market_session_policy(
    session: dict,
    *,
    quotes_fresh: bool,
    positions_reconciled: bool,
) -> dict:
    """Keep market closure distinct from feed failure and gate reopen scanning."""
    state = str(session.get("state") or "UNKNOWN").upper()
    allow_new = state == "OPEN" and quotes_fresh and positions_reconciled
    return {
        "market_state": state,
        "allow_new_positions": allow_new,
        "allow_live_scanning": allow_new,
        "existing_positions_policy": session.get(
            "existing_positions_policy", "PRESERVE_AND_RECONCILE"
        ),
        "treat_stale_quotes_as_market_closed": state in {"CLOSED", "PRE_CLOSE", "REOPENING"},
        "resume_ready": allow_new,
        "resume_blockers": [
            reason for condition, reason in (
                (not quotes_fresh, "FRESH_QUOTES_REQUIRED"),
                (not positions_reconciled, "POSITION_RECONCILIATION_REQUIRED"),
                (state != "OPEN", "MARKET_NOT_OPEN"),
            ) if condition
        ],
        "order_submission_enabled": False,
    }

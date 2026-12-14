from __future__ import annotations

from datetime import datetime, timezone, timedelta
from math import isfinite
from typing import Any

TIMEFRAME_SECONDS = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400, "D1": 86400, "W1": 604800}


def _timestamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        result = value
    else:
        try:
            result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


def _finite(value: Any) -> float:
    result = float(value)
    if not isfinite(result):
        raise ValueError("OHLC and volume values must be finite.")
    return result


def _forex_trading_seconds_between(start: datetime, end: datetime) -> float:
    """Elapsed FX session time, excluding the normal Friday/Saturday/Sunday closure."""
    cursor = start
    active_seconds = 0.0
    while cursor < end:
        weekday = cursor.weekday()
        if weekday == 5 or (weekday == 6 and cursor.hour < 22) or (weekday == 4 and cursor.hour >= 22):
            days_until_sunday = (6 - weekday) % 7
            reopen = (cursor + timedelta(days=days_until_sunday)).replace(
                hour=22, minute=0, second=0, microsecond=0
            )
            if reopen <= cursor:
                reopen += timedelta(days=7)
            cursor = min(end, reopen)
            continue
        if weekday == 4:
            boundary = cursor.replace(hour=22, minute=0, second=0, microsecond=0)
        else:
            boundary = (cursor + timedelta(days=1)).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
        step_end = min(end, boundary)
        if step_end <= cursor:
            break
        active_seconds += (step_end - cursor).total_seconds()
        cursor = step_end
    return active_seconds


def inspect_candles(
    candles: list[dict],
    timeframe: str,
    stale_after_seconds: int | None = None,
    *,
    check_staleness: bool = True,
) -> dict:
    """Inspect candle integrity; optionally assess recency as a separate concern."""
    if not isinstance(candles, list):
        raise ValueError("Candles must be supplied as a list.")
    if not isinstance(timeframe, str):
        raise ValueError("Timeframe must be a string.")
    timeframe = timeframe.strip().upper()
    interval = TIMEFRAME_SECONDS.get(timeframe)
    if interval is None:
        return {"status": "invalid_timeframe", "timeframe": timeframe, "errors": ["Unsupported timeframe."], "warnings": [], "quality_score": 0}
    if stale_after_seconds is not None and (isinstance(stale_after_seconds, bool) or not isinstance(stale_after_seconds, int) or stale_after_seconds <= 0):
        raise ValueError("stale_after_seconds must be a positive integer.")

    errors, warnings, market_observations, timestamps, sources = [], [], [], [], set()
    seen, duplicate_count, malformed_count, valid_ohlc_count = set(), 0, 0, 0

    for index, candle in enumerate(candles):
        if not isinstance(candle, dict):
            malformed_count += 1
            errors.append(f"Row {index}: candle must be an object.")
            continue
        timestamp = _timestamp(candle.get("timestamp"))
        if timestamp is None:
            malformed_count += 1
            errors.append(f"Row {index}: invalid timestamp.")
        else:
            key = timestamp.isoformat()
            if key in seen:
                duplicate_count += 1
            seen.add(key)
            timestamps.append(timestamp)
        try:
            opening, high, low, close = (_finite(candle[key]) for key in ("open", "high", "low", "close"))
            volume = _finite(candle.get("volume", 0) or 0)
            if min(opening, high, low, close) <= 0:
                raise ValueError("OHLC values must be positive.")
            if high < max(opening, close, low):
                raise ValueError("High is below another OHLC value.")
            if low > min(opening, close, high):
                raise ValueError("Low is above another OHLC value.")
            if volume < 0:
                raise ValueError("Volume cannot be negative.")
            valid_ohlc_count += 1
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            malformed_count += 1
            errors.append(f"Row {index}: {str(exc)[:140]}.")
        source = candle.get("source")
        if source is not None and str(source).strip():
            sources.add(str(source).strip())

    ordered = sorted(timestamps)
    out_of_order = timestamps != ordered
    if out_of_order:
        warnings.append("Candle timestamps are not in ascending order.")
    if duplicate_count:
        warnings.append(f"{duplicate_count} duplicate timestamps detected.")
    if len(sources) > 1:
        warnings.append("Multiple data sources are present in this candle series.")

    unique_ordered = sorted(set(timestamps))
    gap_count = 0
    for previous, current in zip(unique_ordered, unique_ordered[1:]):
        elapsed = (current - previous).total_seconds()
        effective_elapsed = (
            _forex_trading_seconds_between(previous, current)
            if timeframe not in {"D1", "W1"} else elapsed
        )
        if effective_elapsed <= interval * 1.5:
            continue
        if timeframe == "D1":
            # FX daily candles do not print on Saturday or Sunday. Count only
            # missing weekday sessions between the observed daily bars.
            cursor = previous.date() + timedelta(days=1)
            missing_sessions = 0
            while cursor < current.date():
                if cursor.weekday() < 5:
                    missing_sessions += 1
                cursor += timedelta(days=1)
            gap_count += missing_sessions
        else:
            gap_count += 1
    if gap_count:
        market_observations.append({"type": "candle_time_discontinuity", "count": gap_count, "interpretation": "Observed spacing between broker candles; retained as market context, not malformed OHLC data."})

    now = datetime.now(timezone.utc)
    latest = max(timestamps) if timestamps else None
    age_seconds = max(0, int((now - latest).total_seconds())) if latest else None
    future_count = sum(timestamp > now + timedelta(seconds=max(5, interval * 0.1)) for timestamp in timestamps)
    if future_count:
        warnings.append(f"{future_count} candle timestamp(s) are unexpectedly in the future.")
    threshold = (
        stale_after_seconds if stale_after_seconds is not None
        else interval * 3 if check_staleness else None
    )
    stale = bool(
        check_staleness and latest and age_seconds is not None
        and threshold is not None and age_seconds > threshold
    )
    if stale:
        warnings.append("Latest candle may be stale.")
    if not candles:
        warnings.append("No candles are available.")

    deductions = min(60, malformed_count * 25) + min(20, duplicate_count * 10)
    deductions += 5 if out_of_order else 0
    deductions += 10 if len(sources) > 1 else 0
    deductions += 20 if stale else 0
    deductions += min(15, future_count * 15)
    status = "failed" if errors else "warning" if warnings else "healthy"
    return {
        "status": status, "timeframe": timeframe, "candle_count": len(candles),
        "valid_timestamp_count": len(timestamps), "valid_ohlc_count": valid_ohlc_count,
        "malformed_count": malformed_count, "duplicate_count": duplicate_count,
        "possible_gap_count": gap_count, "out_of_order": out_of_order,
        "source_count": len(sources), "sources": sorted(sources),
        "latest_timestamp": latest.isoformat() if latest else None,
        "latest_age_seconds": age_seconds, "stale_threshold_seconds": threshold,
        "staleness_checked": check_staleness, "stale": stale,
        "future_timestamp_count": future_count, "quality_score": max(0, 100 - deductions),
        "errors": errors[:100], "warnings": warnings[:100],
        "market_observations": market_observations[:100],
        "method": "Deterministic integrity deductions; diagnostic only, not a market-confidence measure.",
    }

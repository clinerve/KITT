
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


TIMEFRAME_SECONDS = {
    "M1": 60,
    "M5": 300,
    "M15": 900,
    "M30": 1800,
    "H1": 3600,
    "H4": 14400,
    "D1": 86400,
    "W1": 604800,
}


def _timestamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        result = value
    else:
        try:
            text = str(value).replace("Z", "+00:00")
            result = datetime.fromisoformat(text)
        except (TypeError, ValueError):
            return None

    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


def inspect_candles(
    candles: list[dict],
    timeframe: str,
    stale_after_seconds: int | None = None,
) -> dict:
    warnings: list[str] = []
    errors: list[str] = []
    timestamps = []
    seen = set()
    duplicate_count = 0
    malformed_count = 0

    interval = TIMEFRAME_SECONDS.get(timeframe.upper())
    if interval is None:
        return {
            "status": "invalid_timeframe",
            "timeframe": timeframe,
            "errors": ["Unsupported timeframe."],
            "warnings": [],
        }

    for index, candle in enumerate(candles):
        timestamp = _timestamp(candle.get("timestamp"))
        if timestamp is None:
            malformed_count += 1
            errors.append(f"Row {index}: invalid timestamp.")
            continue

        key = timestamp.isoformat()
        if key in seen:
            duplicate_count += 1
        seen.add(key)
        timestamps.append(timestamp)

        try:
            opening = float(candle["open"])
            high = float(candle["high"])
            low = float(candle["low"])
            close = float(candle["close"])
            volume = float(candle.get("volume", 0) or 0)

            if min(opening, high, low, close) <= 0:
                raise ValueError("OHLC values must be positive.")
            if high < max(opening, close, low):
                raise ValueError("High is below another OHLC value.")
            if low > min(opening, close, high):
                raise ValueError("Low is above another OHLC value.")
            if volume < 0:
                raise ValueError("Volume cannot be negative.")

        except (KeyError, TypeError, ValueError) as exc:
            malformed_count += 1
            errors.append(f"Row {index}: {exc}")

    ordered = sorted(timestamps)
    if timestamps != ordered:
        warnings.append("Candle timestamps are not in ascending order.")

    if duplicate_count:
        warnings.append(f"{duplicate_count} duplicate timestamps detected.")

    gap_count = 0
    for previous, current in zip(ordered, ordered[1:]):
        difference = (current - previous).total_seconds()
        if difference > interval * 1.5:
            gap_count += 1

    if gap_count:
        warnings.append(f"{gap_count} possible candle gaps detected.")

    latest = ordered[-1] if ordered else None
    age_seconds = None

    if latest:
        age_seconds = max(
            0,
            int((datetime.now(timezone.utc) - latest).total_seconds()),
        )
        threshold = stale_after_seconds or interval * 3
        if age_seconds > threshold:
            warnings.append("Latest candle may be stale.")

    if not candles:
        warnings.append("No candles are available.")

    status = "failed" if errors else "warning" if warnings else "healthy"

    return {
        "status": status,
        "timeframe": timeframe.upper(),
        "candle_count": len(candles),
        "valid_timestamp_count": len(timestamps),
        "malformed_count": malformed_count,
        "duplicate_count": duplicate_count,
        "possible_gap_count": gap_count,
        "latest_timestamp": latest.isoformat() if latest else None,
        "latest_age_seconds": age_seconds,
        "errors": errors[:100],
        "warnings": warnings,
    }

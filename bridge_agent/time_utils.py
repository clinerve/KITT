"""Timestamp normalization for MT5 broker-server wall-clock epochs.

MT5 timestamps from some broker servers encode server time as epoch values.
Convert them to UTC only when an explicit, verified server UTC offset is set.
"""
from __future__ import annotations

import math


def normalize_mt5_epoch(
    value: int | float,
    server_utc_offset_hours: float,
    *,
    milliseconds: bool = False,
) -> int:
    """Convert a broker-server timestamp to UTC epoch units.

    A server at UTC+2 must be configured with +2; two hours are subtracted.
    Offsets are restricted to quarter-hour increments within real-world
    timezone bounds. The default bridge configuration remains zero (no shift).
    """
    offset = float(server_utc_offset_hours)
    if not math.isfinite(offset) or not -14 <= offset <= 14:
        raise ValueError("MT5 server UTC offset must be finite and between -14 and +14 hours.")
    quarter_hours = offset * 4
    if not math.isclose(quarter_hours, round(quarter_hours), abs_tol=1e-9):
        raise ValueError("MT5 server UTC offset must use 15-minute increments.")
    if not math.isfinite(float(value)) or value <= 0:
        raise ValueError("MT5 timestamp must be a finite positive number.")
    units_per_hour = 3_600_000 if milliseconds else 3_600
    return int(round(float(value) - offset * units_per_hour))

"""Independent Quick intrabar price-action engine.

Quick is not a Long setup workflow. It evaluates live XAUUSD price against
M1 momentum/structure and M5/M15 directional context. The current executable
quote supplies the forming M1 candle direction; no closed-candle retest or
Research setup lifecycle is required.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import math
from typing import Any

STRATEGY_NAME = "QUICK_INTRABAR_PRICE_ACTION"
STRATEGY_VERSION = "2.0.0"
MIN_CANDLES = 20
MAX_QUOTE_AGE_MS = 30_000
SIGNAL_LIFETIME_SECONDS = 15
MAX_SPREAD_ATR = 0.45
MAX_STOP_ATR = 4.0


def _number(row: dict[str, Any], key: str) -> float:
    value = float(row[key])
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"Invalid candle {key}.")
    return value


def _timestamp(value: Any) -> datetime:
    if isinstance(value, bool):
        raise ValueError("Candle timestamp is invalid.")
    if isinstance(value, (int, float)):
        parsed = datetime.fromtimestamp(float(value) / (1000 if value > 10_000_000_000 else 1), timezone.utc)
    else:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("Candle timestamps must include a timezone.")
        parsed = parsed.astimezone(timezone.utc)
    return parsed


def _candles(rows: list[dict[str, Any]], timeframe: str) -> list[dict[str, Any]]:
    if not isinstance(rows, list) or len(rows) < MIN_CANDLES:
        raise ValueError(f"At least {MIN_CANDLES} {timeframe} candles are required for trend calculation.")
    result = rows[-80:]
    previous: datetime | None = None
    for row in result:
        if not isinstance(row, dict):
            raise ValueError("Candle record is malformed.")
        stamp = _timestamp(row.get("timestamp"))
        if previous is not None and stamp <= previous:
            raise ValueError("Candles must be strictly chronological.")
        previous = stamp
        opening, high, low, close = (_number(row, key) for key in ("open", "high", "low", "close"))
        if high < max(opening, close, low) or low > min(opening, close):
            raise ValueError("Candle OHLC geometry is invalid.")
        if row.get("is_closed", 1) not in (1, True):
            raise ValueError("Trend context must use completed historical candles.")
    return result


def _ema(values: list[float], period: int) -> float:
    if len(values) < period:
        raise ValueError("Insufficient candles for trend calculation.")
    alpha = 2.0 / (period + 1.0)
    result = sum(values[:period]) / period
    for value in values[period:]:
        result = alpha * value + (1.0 - alpha) * result
    return result


def _trend(rows: list[dict[str, Any]], live_price: float | None = None) -> str:
    closes = [float(row["close"]) for row in rows]
    fast = _ema(closes, 5)
    slow = _ema(closes, 13)
    # Apply the live executable quote to each timeframe's EMA context so M1,
    # M5 and M15 directional readings refresh between candle closes.
    latest = float(live_price) if live_price is not None else closes[-1]
    if fast > slow and latest >= fast:
        return "UP"
    if fast < slow and latest <= fast:
        return "DOWN"
    return "SIDEWAYS"


def _atr(rows: list[dict[str, Any]], period: int = 14) -> float:
    if len(rows) < period + 1:
        raise ValueError("Insufficient M1 candles for volatility calculation.")
    ranges = []
    for index in range(len(rows) - period, len(rows)):
        row = rows[index]
        previous_close = float(rows[index - 1]["close"])
        ranges.append(max(
            float(row["high"]) - float(row["low"]),
            abs(float(row["high"]) - previous_close),
            abs(float(row["low"]) - previous_close),
        ))
    value = sum(ranges) / period
    if not math.isfinite(value) or value <= 0:
        raise ValueError("M1 volatility is not usable.")
    return value


def scan_quick_opportunity(
    *,
    symbol: str,
    m1_candles: list[dict[str, Any]],
    m5_candles: list[dict[str, Any]],
    m15_candles: list[dict[str, Any]],
    bid: float,
    ask: float,
    tick_time_msc: int,
    point: float,
    source: str,
    current_m1_candle: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Calculate a live BUY/SELL action from price, candle time and trend context.

    M1/M5/M15 historical candles establish directional context. The latest
    authenticated quote represents the forming M1 candle and can trigger an
    intrabar action before that candle closes.
    """
    if symbol != "XAUUSD":
        return {"status": "held", "reason": "QUICK_SYMBOL_FOCUS_XAUUSD"}
    m1 = _candles(m1_candles, "M1")
    m5 = _candles(m5_candles, "M5")
    m15 = _candles(m15_candles, "M15")
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("Quick strategy clock must be timezone-aware.")
    current = current.astimezone(timezone.utc)

    try:
        bid_value, ask_value, point_value = float(bid), float(ask), float(point)
        tick_value = int(tick_time_msc)
    except (TypeError, ValueError, OverflowError):
        return {"status": "held", "reason": "INVALID_LIVE_QUOTE"}
    if (
        not all(math.isfinite(value) and value > 0 for value in (bid_value, ask_value, point_value))
        or ask_value < bid_value or tick_value <= 0
    ):
        return {"status": "held", "reason": "INVALID_LIVE_QUOTE"}
    quote_time = datetime.fromtimestamp(tick_value / 1000, timezone.utc)
    quote_age_ms = int((current - quote_time).total_seconds() * 1000)
    if quote_age_ms < -1_000 or quote_age_ms > MAX_QUOTE_AGE_MS:
        return {"status": "held", "reason": "LIVE_QUOTE_TEMPORARILY_UNAVAILABLE", "quote_age_ms": quote_age_ms}
    if not isinstance(current_m1_candle, dict):
        return {"status": "held", "reason": "LIVE_M1_CANDLE_UNAVAILABLE"}
    try:
        current_m1_start = _timestamp(current_m1_candle.get("timestamp_msc"))
        current_m1_open = _number(current_m1_candle, "open")
        current_m1_high = _number(current_m1_candle, "high")
        current_m1_low = _number(current_m1_candle, "low")
        current_m1_close = _number(current_m1_candle, "close")
    except (TypeError, ValueError, OverflowError):
        return {"status": "held", "reason": "LIVE_M1_CANDLE_INVALID"}
    current_m1_age = (quote_time - current_m1_start).total_seconds()
    if (
        current_m1_age < -1.0 or current_m1_age > 62.0
        or current_m1_high < max(current_m1_open, current_m1_close, current_m1_low)
        or current_m1_low > min(current_m1_open, current_m1_close)
    ):
        return {"status": "held", "reason": "LIVE_M1_CANDLE_INVALID", "candle_age_seconds": current_m1_age}

    # A 3-6 second data interruption does not invalidate the session or its
    # candle context. It only matters if the executable quote itself expires.
    timeframes = (("M1", m1, 60), ("M5", m5, 300), ("M15", m15, 900))
    candle_ages: dict[str, float] = {}
    for name, rows, seconds in timeframes:
        latest_start = _timestamp(rows[-1]["timestamp"])
        age = (quote_time - (latest_start + timedelta(seconds=seconds))).total_seconds()
        candle_ages[name] = round(age, 3)
        if age < -1.0 or age > seconds + 60:
            return {
                "status": "held", "reason": "CANDLE_CONTEXT_TEMPORARILY_UNAVAILABLE",
                "timeframe": name, "candle_age_seconds": candle_ages[name],
            }

    midpoint = (bid_value + ask_value) / 2.0
    spread = ask_value - bid_value
    atr = _atr(m1)
    if spread > atr * MAX_SPREAD_ATR:
        return {
            "status": "held", "reason": "SPREAD_TOO_WIDE",
            "spread": spread, "atr": atr, "spread_atr": spread / atr,
        }

    m5_trend = _trend(m5, midpoint)
    m15_trend = _trend(m15, midpoint)
    m1_trend = _trend(m1, midpoint)
    last_closed = m1[-1]
    previous_close = float(last_closed["close"])
    m1_fast = _ema([float(row["close"]) for row in m1], 5)
    current_candle_direction = (
        "UP" if midpoint > current_m1_open + point_value
        else "DOWN" if midpoint < current_m1_open - point_value
        else "FLAT"
    )
    current_m1_direction = (
        "UP" if current_candle_direction == "UP" and midpoint >= m1_fast
        else "DOWN" if current_candle_direction == "DOWN" and midpoint <= m1_fast
        else "SIDEWAYS"
    )

    if m5_trend == "SIDEWAYS" or m15_trend == "SIDEWAYS" or m5_trend != m15_trend:
        return {
            "status": "held", "reason": "HIGHER_TIMEFRAME_DIRECTION_NOT_ALIGNED",
            "m1_trend": m1_trend, "m5_trend": m5_trend, "m15_trend": m15_trend,
            "current_m1_direction": current_m1_direction,
        }
    direction = "BUY" if m5_trend == "UP" else "SELL"
    expected_direction = "UP" if direction == "BUY" else "DOWN"
    if current_m1_direction != expected_direction:
        return {
            "status": "held", "reason": "M1_INTRABAR_DIRECTION_NOT_ALIGNED",
            "m1_trend": m1_trend, "m5_trend": m5_trend, "m15_trend": m15_trend,
            "current_m1_direction": current_m1_direction,
        }

    # Intrabar structure trigger: current executable price moves beyond the
    # recent completed M1 range. This is a momentum/structure action, not a
    # retest, zone, setup or candle-close confirmation.
    recent = m1[-3:]
    if direction == "BUY":
        structure_level = max(float(row["high"]) for row in recent)
        structure_triggered = midpoint > structure_level
        entry = ask_value
        stop = min(float(row["low"]) for row in recent) - max(spread, atr * 0.15, point_value * 3)
        risk_distance = entry - stop
        target = entry + max(risk_distance * 1.5, atr * 0.75)
    else:
        structure_level = min(float(row["low"]) for row in recent)
        structure_triggered = midpoint < structure_level
        entry = bid_value
        stop = max(float(row["high"]) for row in recent) + max(spread, atr * 0.15, point_value * 3)
        risk_distance = stop - entry
        target = entry - max(risk_distance * 1.5, atr * 0.75)
    if not structure_triggered:
        return {
            "status": "held", "reason": "INTRABAR_PRICE_HAS_NOT_CROSSED_M1_STRUCTURE",
            "direction": direction, "structure_level": structure_level,
            "current_price": midpoint, "m1_trend": m1_trend,
            "m5_trend": m5_trend, "m15_trend": m15_trend,
        }
    if risk_distance <= spread * 1.5 or risk_distance > atr * MAX_STOP_ATR:
        return {
            "status": "held", "reason": "CURRENT_PRICE_STOP_DISTANCE_NOT_ACTIONABLE",
            "risk_distance": risk_distance, "atr": atr, "spread": spread,
        }

    candle_close_at = current_m1_start + timedelta(minutes=1)
    seconds_to_m1_close = max(0.0, (candle_close_at - quote_time).total_seconds())
    action_evidence = {
        "m1_trend": m1_trend,
        "m5_trend": m5_trend,
        "m15_trend": m15_trend,
        "current_m1_direction": current_m1_direction,
        "current_m1_open_price": current_m1_open,
        "current_m1_close": current_m1_close,
        "current_m1_high": current_m1_high,
        "current_m1_low": current_m1_low,
        "current_m1_candle_age_seconds": round(current_m1_age, 3),
        "current_price": midpoint,
        "m1_structure_level": structure_level,
        "m1_structure_triggered": True,
        "seconds_to_m1_close": round(seconds_to_m1_close, 3),
        "candle_ages_seconds": candle_ages,
        "quote_age_ms": quote_age_ms,
    }
    breakout_extension = (
        midpoint - structure_level if direction == "BUY"
        else structure_level - midpoint
    )
    action_step = max(atr * 0.25, point_value * 5)
    progress_bucket = int(max(0.0, breakout_extension) / action_step)
    structure_bucket = int(round(structure_level / point_value))
    # Deduplicate the same price-action phase across quote ticks, while allowing
    # a fresh action after price extends by another quarter ATR inside the bar.
    fingerprint = hashlib.sha256(
        f"{symbol}|{direction}|{current_m1_start.isoformat()}|{structure_bucket}|{progress_bucket}".encode()
    ).hexdigest()[:20]
    signal = {
        "id": f"quick-{symbol.lower()}-{direction.lower()}-{fingerprint}",
        "symbol": symbol,
        "direction": direction,
        "status": "PENDING",
        "timeframe": "M1",
        "entry_price": entry,
        "stop_loss": stop,
        "target_1": target,
        "target_2": None,
        "target_3": None,
        "score": 80 + (5 if m1_trend == expected_direction else 0),
        "strategy_name": STRATEGY_NAME,
        "strategy_version": STRATEGY_VERSION,
        "candle_timestamp": _timestamp(last_closed["timestamp"]).isoformat(),
        "expires_at": (current + timedelta(seconds=SIGNAL_LIFETIME_SECONDS)).isoformat(),
        "source": source,
        "atr": atr,
        "m5_bias": m5_trend,
        "m15_bias": m15_trend,
        "action_evidence": action_evidence,
    }
    return {
        "status": "candidate",
        "signal": signal,
        "strategy_action": {
            "action": direction,
            "execution_timing": "INTRABAR",
            "reason": "M1_INTRABAR_STRUCTURE_BREAK_WITH_M5_M15_TREND_ALIGNMENT",
            "evidence": action_evidence,
        },
        "risk_assessment": {
            "decision": "calculated_price_action",
            "execution_enabled": False,
            "atr": atr,
            "risk_distance": risk_distance,
            "reward_distance": abs(target - entry),
            "reward_risk": abs(target - entry) / risk_distance,
            "checks": {
                "live_quote_usable": True,
                "m1_intrabar_direction": True,
                "m5_trend_aligned": True,
                "m15_trend_aligned": True,
                "intrabar_structure_triggered": True,
                "spread_within_strategy_limit": True,
            },
        },
    }

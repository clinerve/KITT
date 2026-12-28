""""Independent, closed-candle Quick price-action opportunity scanner.

The scanner combines multi-touch support/resistance, displacement supply/demand,
liquidity sweeps, rejection candles, micro-structure breaks and M5 trend context.
It proposes candidates only; it never authorizes or submits broker orders.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import math
from typing import Any

STRATEGY_NAME = "QUICK_PRICE_ACTION_RETEST"
STRATEGY_VERSION = "1.1.0"
MIN_SCORE = 78
MIN_REWARD_RISK = 1.5
MAX_QUOTE_AGE_MS = 3_000
MAX_SPREAD_ATR = 0.15
ZONE_LOOKBACK = 90
MAX_SIGNAL_AGE_SECONDS = 90


def _number(row: dict[str, Any], key: str) -> float:
    value = float(row[key])
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"Invalid candle {key}.")
    return value


def _validate_candles(rows: list[dict[str, Any]], minimum: int) -> list[dict[str, Any]]:
    if not isinstance(rows, list) or len(rows) < minimum:
        raise ValueError(f"At least {minimum} closed candles are required.")
    result = rows[-160:]
    previous = None
    for row in result:
        if not isinstance(row, dict) or row.get("is_closed", 1) not in (1, True):
            raise ValueError("Quick scanner accepts closed candles only.")
        stamp = str(row.get("timestamp") or "")
        if not stamp:
            raise ValueError("Candle timestamp is required.")
        if previous is not None and stamp <= previous:
            raise ValueError("Candles must be strictly chronological.")
        previous = stamp
        o, h, low, close = (_number(row, key) for key in ("open", "high", "low", "close"))
        if h < max(o, close, low) or low > min(o, close):
            raise ValueError("Candle OHLC geometry is invalid.")
    return result


def _atr(rows: list[dict[str, Any]], period: int = 14) -> float:
    if len(rows) < period + 1:
        raise ValueError("Insufficient candles for ATR.")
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
        raise ValueError("ATR is not usable.")
    return value


def _ema(values: list[float], period: int) -> float:
    if len(values) < period:
        raise ValueError("Insufficient values for EMA.")
    alpha = 2.0 / (period + 1.0)
    value = sum(values[:period]) / period
    for item in values[period:]:
        value = alpha * item + (1.0 - alpha) * value
    return value


def _market_bias(rows: list[dict[str, Any]]) -> str:
    closes = [float(row["close"]) for row in rows[-40:]]
    fast = _ema(closes, 9)
    slow = _ema(closes, 21)
    latest = closes[-1]
    if fast > slow and latest > fast:
        return "BULLISH"
    if fast < slow and latest < fast:
        return "BEARISH"
    return "NEUTRAL"


def _pivot_levels(rows: list[dict[str, Any]], field: str, side: str,
                  tolerance: float) -> list[dict[str, Any]]:
    points = []
    for index in range(2, len(rows) - 2):
        value = float(rows[index][field])
        window = [float(rows[j][field]) for j in range(index - 2, index + 3) if j != index]
        is_pivot = value < min(window) if side == "SUPPORT" else value > max(window)
        if is_pivot:
            points.append({"price": value, "index": index})
    clusters: list[list[dict[str, Any]]] = []
    for point in points:
        match = next((cluster for cluster in clusters
                      if abs(point["price"] - sum(x["price"] for x in cluster) / len(cluster)) <= tolerance), None)
        if match is None:
            clusters.append([point])
        else:
            match.append(point)
    levels = []
    for cluster in clusters:
        touches = len(cluster)
        if touches < 2:
            continue
        levels.append({
            "low": min(x["price"] for x in cluster) - tolerance * 0.30,
            "high": max(x["price"] for x in cluster) + tolerance * 0.30,
            "mid": sum(x["price"] for x in cluster) / touches,
            "touches": touches,
            "kind": side,
            "displacement": False,
            "age_bars": len(rows) - 1 - max(x["index"] for x in cluster),
        })
    return levels


def _displacement_zones(rows: list[dict[str, Any]], atr: float) -> list[dict[str, Any]]:
    zones = []
    start = max(3, len(rows) - ZONE_LOOKBACK)
    for index in range(start, len(rows) - 1):
        impulse = rows[index + 1]
        base = rows[index - 2:index + 1]
        base_high = max(float(x["high"]) for x in base)
        base_low = min(float(x["low"]) for x in base)
        base_range = base_high - base_low
        impulse_open = float(impulse["open"])
        impulse_close = float(impulse["close"])
        body = abs(impulse_close - impulse_open)
        if base_range > atr * 1.20 or body < atr * 1.20:
            continue
        if impulse_close > impulse_open and impulse_close > base_high:
            kind = "DEMAND"
        elif impulse_close < impulse_open and impulse_close < base_low:
            kind = "SUPPLY"
        else:
            continue
        # A zone is considered fresh only until a later candle trades back
        # through its distal edge. Count retests separately from pivot touches.
        later = rows[index + 2:]
        distal = base_low if kind == "DEMAND" else base_high
        invalidated = any(
            float(row["low"]) <= distal if kind == "DEMAND"
            else float(row["high"]) >= distal
            for row in later
        )
        if invalidated:
            continue
        zones.append({
            "low": base_low, "high": base_high, "mid": (base_low + base_high) / 2,
            "touches": 0, "kind": kind, "displacement": True,
            "age_bars": len(rows) - 2 - index,
        })
    return zones[-20:]


def _rejection(candle: dict[str, Any], direction: str) -> bool:
    o, h, low, close = (float(candle[k]) for k in ("open", "high", "low", "close"))
    body = max(abs(close - o), 1e-12)
    lower_wick = min(o, close) - low
    upper_wick = h - max(o, close)
    span = max(h - low, 1e-12)
    if direction == "BUY":
        return close > o and lower_wick >= body * 1.2 and close >= low + span * 0.65
    return close < o and upper_wick >= body * 1.2 and close <= low + span * 0.35


def _liquidity_sweep(rows: list[dict[str, Any]], direction: str) -> bool:
    candle = rows[-1]
    prior = rows[-7:-1]
    if len(prior) < 5:
        return False
    if direction == "BUY":
        prior_low = min(float(row["low"]) for row in prior)
        return float(candle["low"]) < prior_low and float(candle["close"]) > prior_low
    prior_high = max(float(row["high"]) for row in prior)
    return float(candle["high"]) > prior_high and float(candle["close"]) < prior_high


def _round_level_confluence(symbol: str, price: float, tolerance: float) -> bool:
    step = 5.0 if symbol == "XAUUSD" else 0.005
    nearest = round(price / step) * step
    return abs(price - nearest) <= tolerance


def scan_quick_opportunity(
    *,
    symbol: str,
    m1_candles: list[dict[str, Any]],
    m5_candles: list[dict[str, Any]],
    bid: float,
    ask: float,
    tick_time_msc: int,
    point: float,
    source: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Return one high-confluence M1 retest candidate or a fail-closed hold."""
    if symbol not in {"XAUUSD", "EURUSD"}:
        return {"status": "held", "reason": "UNSUPPORTED_SYMBOL"}
    m1 = _validate_candles(m1_candles, 30)
    m5 = _validate_candles(m5_candles, 30)
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("Scanner clock must be timezone-aware.")
    current = current.astimezone(timezone.utc)
    if not all(math.isfinite(float(x)) and float(x) > 0 for x in (bid, ask, point)) or ask < bid:
        return {"status": "held", "reason": "INVALID_QUOTE"}
    age_ms = int(current.timestamp() * 1000) - int(tick_time_msc)
    if age_ms < -1_000 or age_ms > MAX_QUOTE_AGE_MS:
        return {"status": "held", "reason": "QUOTE_STALE", "quote_age_ms": age_ms}
    atr = _atr(m1)
    spread = ask - bid
    if spread > atr * MAX_SPREAD_ATR:
        return {"status": "held", "reason": "SPREAD_TOO_WIDE", "spread_atr": spread / atr}
    atr5 = _atr(m5)
    tolerance = max(atr5 * 0.12, spread * 2.0, point * 5.0)
    zones = (
        _pivot_levels(m5, "low", "SUPPORT", tolerance)
        + _pivot_levels(m5, "high", "RESISTANCE", tolerance)
        + _displacement_zones(m5, atr5)
    )
    if not zones:
        return {"status": "held", "reason": "NO_CONFIRMED_PRICE_ZONES"}
    bias = _market_bias(m5)
    last, previous = m1[-1], m1[-2]
    midpoint = (bid + ask) / 2
    buffer = max(atr * 0.12, spread * 1.5, point * 3.0)
    candidates = []
    for zone in zones:
        direction = "BUY" if zone["kind"] in {"SUPPORT", "DEMAND"} else "SELL"
        if direction == "BUY":
            touched = float(last["low"]) <= zone["high"] + buffer and float(last["low"]) >= zone["low"] - buffer
            structure = float(last["close"]) > float(previous["high"])
        else:
            touched = float(last["high"]) >= zone["low"] - buffer and float(last["high"]) <= zone["high"] + buffer
            structure = float(last["close"]) < float(previous["low"])
        quote_near = zone["low"] - buffer <= midpoint <= zone["high"] + buffer
        rejection = _rejection(last, direction)
        sweep = _liquidity_sweep(m1, direction)
        trend_aligned = bias == ("BULLISH" if direction == "BUY" else "BEARISH")
        trend_opposed = bias == ("BEARISH" if direction == "BUY" else "BULLISH")
        if not (touched and quote_near and structure and rejection):
            continue
        # Counter-trend trades require a confirmed liquidity grab and reclaim.
        if trend_opposed and not sweep:
            continue
        entry = ask if direction == "BUY" else bid
        stop = min(zone["low"], float(last["low"])) - buffer if direction == "BUY" else max(zone["high"], float(last["high"])) + buffer
        risk = abs(entry - stop)
        if risk <= spread * 2.0:
            continue
        opposing_kinds = {"RESISTANCE", "SUPPLY"} if direction == "BUY" else {"SUPPORT", "DEMAND"}
        opposing = [z for z in zones if z["kind"] in opposing_kinds]
        if direction == "BUY":
            targets = [z["low"] for z in opposing if z["low"] > entry]
            target = min(targets) if targets else entry + risk * 1.8
        else:
            targets = [z["high"] for z in opposing if z["high"] < entry]
            target = max(targets) if targets else entry - risk * 1.8
        reward = abs(target - entry)
        reward_risk = reward / risk
        if reward_risk < MIN_REWARD_RISK:
            continue
        round_level = _round_level_confluence(symbol, zone["mid"], tolerance)
        touches = int(zone["touches"])
        # Touches improve confidence only up to three; heavily retested levels
        # are treated as consumed rather than infinitely stronger.
        touch_score = 10 if touches in {2, 3} else 4 if touches == 1 else -5
        score = (
            25
            + (15 if zone["displacement"] else 0)
            + touch_score
            + 15  # rejection candle
            + 15  # micro-structure break
            + (12 if sweep else 0)
            + (8 if trend_aligned else 0)
            + (5 if round_level else 0)
            + (5 if zone["age_bars"] <= 18 else 0)
        )
        if score < MIN_SCORE:
            continue
        confluences = [
            zone["kind"], "CLOSED_M1_REJECTION", "M1_STRUCTURE_BREAK",
        ]
        if zone["displacement"]:
            confluences.append("M5_DISPLACEMENT_ZONE")
        if touches >= 2:
            confluences.append(f"MULTI_TOUCH_{touches}")
        if sweep:
            confluences.append("LIQUIDITY_SWEEP_RECLAIM")
        if trend_aligned:
            confluences.append("M5_TREND_ALIGNED")
        if round_level:
            confluences.append("ROUND_NUMBER_CONFLUENCE")
        candidates.append((score, risk, direction, zone, entry, stop, target,
                           reward_risk, confluences, bias))
    if not candidates:
        return {"status": "held", "reason": "NO_CONFIRMED_RETEST"}
    score, risk, direction, zone, entry, stop, target, reward_risk, confluences, bias = max(
        candidates, key=lambda x: (x[0], x[7], -x[1])
    )
    candle_stamp = str(last["timestamp"])
    zone_key = f'{zone["kind"]}:{zone["low"]:.8f}:{zone["high"]:.8f}'
    fingerprint = hashlib.sha256(f"{symbol}|{direction}|{candle_stamp}|{zone_key}".encode()).hexdigest()[:20]
    setup_id = f"quick-{symbol.lower()}-{direction.lower()}-{fingerprint}"
    return {
        "status": "candidate",
        "setup": {
            "id": setup_id, "symbol": symbol, "direction": direction, "status": "PENDING",
            "timeframe": "M1", "entry_price": entry, "stop_loss": stop,
            "target_1": target, "target_2": None, "target_3": None,
            "score": int(score), "strategy_name": STRATEGY_NAME,
            "strategy_version": STRATEGY_VERSION, "candle_timestamp": candle_stamp,
            "expires_at": (current + timedelta(seconds=MAX_SIGNAL_AGE_SECONDS)).isoformat(),
            "source": source, "atr": atr, "m5_bias": bias,
            "confluences": confluences,
            "zone": {key: zone[key] for key in ("kind", "low", "high", "touches", "displacement", "age_bars")},
            "spread": spread, "quote_age_ms": age_ms,
        },
        "risk_assessment": {
            "decision": "approved_for_delivery", "execution_enabled": False,
            "checks": {
                "fresh_quote": True, "closed_candles": True, "confirmed_zone_retest": True,
                "rejection_and_structure_confirmation": True, "liquidity_sweep_or_trend_context": True,
                "spread_within_limit": True, "minimum_reward_risk": True,
                "short_signal_expiry": True,
            },
            "atr": atr, "risk_distance": risk, "reward_distance": abs(target - entry),
            "reward_risk": reward_risk, "zone": zone, "confluences": confluences,
        },
    }

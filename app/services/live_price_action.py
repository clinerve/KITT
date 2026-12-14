from __future__ import annotations

from math import isfinite
from typing import Any

from app.intelligence.regime import analyse_market_regime
from app.intelligence.structure import classify_structure, detect_swing_points
from app.services.research_liquidity_sweeps import analyse_liquidity_sweeps


def _atr(candles: list[dict[str, Any]], period: int = 14) -> float | None:
    if len(candles) < period + 1:
        return None
    ranges = []
    for index in range(1, len(candles)):
        current, previous = candles[index], candles[index - 1]
        high, low = float(current["high"]), float(current["low"])
        previous_close = float(previous["close"])
        value = max(high - low, abs(high - previous_close), abs(low - previous_close))
        if not isfinite(value) or value < 0:
            raise ValueError("Candles contain invalid true-range values.")
        ranges.append(value)
    result = sum(ranges[:period]) / period
    for value in ranges[period:]:
        result = ((result * (period - 1)) + value) / period
    return result


def _levels(swings: dict[str, Any], close: float, atr: float | None) -> dict[str, Any]:
    highs = swings.get("swing_highs") or []
    lows = swings.get("swing_lows") or []
    tolerance = atr * 0.25 if atr and atr > 0 else 0.0

    def cluster(points: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
        groups: list[list[dict[str, Any]]] = []
        for point in points:
            price = float(point["price"])
            match = next(
                (group for group in groups
                 if abs(price - sum(float(item["price"]) for item in group) / len(group)) <= tolerance),
                None,
            )
            if match is None:
                groups.append([point])
            else:
                match.append(point)
        output = []
        for group in groups:
            price = sum(float(item["price"]) for item in group) / len(group)
            if (kind == "support" and price <= close) or (kind == "resistance" and price >= close):
                output.append({
                    "type": kind,
                    "price": round(price, 10),
                    "touches": len(group),
                    "first_timestamp": group[0].get("timestamp"),
                    "last_timestamp": group[-1].get("timestamp"),
                    "distance": round(abs(close - price), 10),
                    "distance_atr": round(abs(close - price) / atr, 3) if atr else None,
                    "confirmation_policy": "All contributing swing points were confirmed by subsequent candles.",
                })
        return sorted(output, key=lambda item: item["distance"])

    return {
        "support": cluster(lows, "support"),
        "resistance": cluster(highs, "resistance"),
        "zone_merge_tolerance_atr": 0.25,
        "method": "Confirmed swing points clustered within one quarter ATR; zones are descriptive price references.",
    }


def _price_gap_events(candles: list[dict[str, Any]], atr: float | None) -> list[dict[str, Any]]:
    events = []
    for index in range(1, len(candles)):
        previous, current = candles[index - 1], candles[index]
        previous_close, opening = float(previous['close']), float(current['open'])
        displacement = opening - previous_close
        if displacement == 0:
            continue
        size = abs(displacement)
        size_atr = size / atr if atr and atr > 0 else None
        direction = 'bullish' if displacement > 0 else 'bearish'
        lower, upper = sorted((previous_close, opening))
        later = candles[index + 1:]
        if direction == 'bullish':
            extreme = min((float(item['low']) for item in later), default=None)
            fill_state = 'untouched' if extreme is None or extreme >= upper else 'partially_filled' if extreme > lower else 'fully_filled'
        else:
            extreme = max((float(item['high']) for item in later), default=None)
            fill_state = 'untouched' if extreme is None or extreme <= lower else 'partially_filled' if extreme < upper else 'fully_filled'
        events.append({'timestamp': current.get('timestamp'), 'direction': direction, 'previous_close': previous_close, 'next_open': opening, 'zone_low': lower, 'zone_high': upper, 'size': size, 'size_atr': round(size_atr, 4) if size_atr is not None else None, 'magnitude': 'large' if size_atr is not None and size_atr >= 0.5 else 'moderate' if size_atr is not None and size_atr >= 0.1 else 'small_or_unscaled', 'fill_state': fill_state, 'interpretation': 'Observed close-to-open displacement; no synthetic candle or interpolated price was added.'})
    return events[-20:]


def analyse_live_price_action(
    candles: list[dict[str, Any]],
    swing_window: int = 3,
    latest_bar_closed_verified: bool = False,
) -> dict[str, Any]:
    """Describe price action using explicitly verified closed bars when available."""
    if not isinstance(candles, list):
        raise ValueError("candles must be a list.")
    if len(candles) < 8:
        return {
            "status": "insufficient_data",
            "structure": {"status": "insufficient_data", "classification": "unknown", "direction": "unknown"},
            "regime": {"status": "insufficient_data", "regime": "unknown"},
            "levels": {"support": [], "resistance": []},
            "recent_sweeps": [],
            "latest_bar_policy": "Latest stored candle excluded because provider closure state is not supplied.",
        }

    if latest_bar_closed_verified:
        if candles[-1].get("is_closed") is not True:
            return {
                "status": "unverified_finality",
                "structure": {"status": "unavailable", "classification": "unknown", "direction": "unknown"},
                "regime": {"status": "unavailable", "regime": "unknown"},
                "levels": {"support": [], "resistance": []},
                "recent_sweeps": [],
                "latest_bar_policy": "Latest candle is not explicitly marked closed.",
                "controls": {"broker_execution": False},
            }
        confirmed = candles
    else:
        confirmed = candles[:-1]
    close = float(confirmed[-1]["close"])
    if not isfinite(close) or close <= 0:
        raise ValueError("Latest confirmed candle close must be finite and positive.")

    swings = detect_swing_points(confirmed, window=swing_window)
    structure = classify_structure(swings)
    atr = _atr(confirmed)
    try:
        regime = analyse_market_regime(confirmed)
    except (TypeError, ValueError, KeyError) as exc:
        regime = {"status": "invalid_data", "regime": "unknown", "error": str(exc)[:200]}

    levels = _levels(swings, close, atr)
    price_gaps = _price_gap_events(confirmed, atr)
    sweep_analysis = analyse_liquidity_sweeps(
        confirmed,
        start_index=max(0, len(confirmed) - 30),
        end_index_exclusive=len(confirmed),
        swing_window=swing_window,
    )
    recent_sweeps = (sweep_analysis.get("events") or [])[-5:]

    return {
        "status": "ready" if swings.get("status") == "ready" else "partial",
        "structure": structure,
        "regime": regime,
        "atr": atr,
        "levels": levels,
        "price_gaps": price_gaps,
        "price_gap_count": len(price_gaps),
        "recent_sweeps": recent_sweeps,
        "sweep_context": {
            "status": sweep_analysis.get("status"),
            "events_in_window": sweep_analysis.get("event_count", 0),
            "lookback_scored_bars": min(30, len(confirmed)),
            "interpretation": "Historical OHLC wick-through/close-back patterns only; not evidence of actual resting liquidity.",
        },
        "latest_bar_policy": (
            "All supplied candles were explicitly verified closed."
            if latest_bar_closed_verified
            else "The newest stored candle was excluded because finality was not verified."
        ),
        "controls": {
            "latest_potentially_forming_candle_excluded": not latest_bar_closed_verified,
            "latest_bar_closed_verified": latest_bar_closed_verified,
            "swing_points_confirmed_by_right_side_bars": True,
            "lookahead_bias_controls": True,
            "broker_execution": False,
        },
    }

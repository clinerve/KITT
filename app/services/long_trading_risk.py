"""Conservative stop-loss exposure calculations for broker Long positions."""
from __future__ import annotations

import math
from typing import Any


def position_stop_risk_cash(position: dict[str, Any], instrument: dict[str, Any]) -> float:
    """Return remaining adverse stop exposure; profitable stops carry zero downside risk.

    A stop beyond entry locks in profit (before costs), so using absolute distance
    would incorrectly reserve fresh risk against already-protected positions.
    Missing or malformed broker facts fail closed.
    """
    if not isinstance(position, dict) or not isinstance(instrument, dict):
        raise ValueError("A broker position and instrument specification are required.")

    direction = str(position.get("direction", position.get("type", ""))).upper()
    direction = "BUY" if direction in {"BUY", "0"} else "SELL" if direction in {"SELL", "1"} else ""
    try:
        entry = float(position.get("price_open") or 0)
        stop = float(position.get("stop_loss") or 0)
        volume = float(position.get("volume") or 0)
        tick_size = float(instrument.get("trade_tick_size") or 0)
        tick_value = float(instrument.get("trade_tick_value_loss") or instrument.get("trade_tick_value") or 0)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError("Every open Long position needs valid stop and broker tick-value data.") from error

    values = (entry, stop, volume, tick_size, tick_value)
    if direction not in {"BUY", "SELL"} or not all(math.isfinite(v) and v > 0 for v in values):
        raise ValueError("Every open Long position needs a verified stop and broker tick-value data.")

    adverse_distance = entry - stop if direction == "BUY" else stop - entry
    if adverse_distance <= 0:
        return 0.0
    risk_cash = (adverse_distance / tick_size) * tick_value * volume
    if not math.isfinite(risk_cash) or risk_cash < 0:
        raise ValueError("Open Long position stop-risk calculation is invalid.")
    return risk_cash

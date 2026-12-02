import numpy as np


def classify_market_regime(
    indicators,
    atr_history
):
    if indicators["status"] != "ready":
        return {
            "status": "insufficient_data",
            "regime": "unknown"
        }

    valid_atr = [
        float(value)
        for value in atr_history
        if value is not None
        and np.isfinite(float(value))
        and float(value) > 0
    ]

    if len(valid_atr) < 20:
        return {
            "status": "insufficient_data",
            "regime": "unknown",
            "reason": "Insufficient ATR history"
        }

    current_atr = indicators["atr_14"]
    baseline_atr = float(np.median(valid_atr))

    volatility_ratio = (
        current_atr / baseline_atr
        if baseline_atr else None
    )

    ema_distance = abs(
        indicators["ema_20"] - indicators["ema_50"]
    )

    trend_strength = (
        ema_distance / current_atr
        if current_atr > 0 else 0
    )

    if volatility_ratio >= 1.5:
        volatility = "high"

    elif volatility_ratio <= 0.7:
        volatility = "low"

    else:
        volatility = "normal"

    if trend_strength >= 0.5:
        regime = "trending"

    elif trend_strength <= 0.25:
        regime = "ranging"

    else:
        regime = "transitional"

    return {
        "status": "ready",
        "regime": regime,
        "volatility": volatility,
        "volatility_ratio": round(
            volatility_ratio, 4
        ),
        "trend_strength": round(
            trend_strength, 4
        )
    }

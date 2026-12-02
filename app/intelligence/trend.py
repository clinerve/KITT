def classify_trend(indicators):
    if indicators["status"] != "ready":
        return {
            "status": "insufficient_data",
            "classification": "unknown"
        }

    ema_20 = indicators["ema_20"]
    ema_50 = indicators["ema_50"]

    previous_ema_20 = indicators["previous_ema_20"]

    if ema_20 > ema_50 and ema_20 > previous_ema_20:
        trend = "bullish"

    elif ema_20 < ema_50 and ema_20 < previous_ema_20:
        trend = "bearish"

    else:
        trend = "mixed"

    return {
        "status": "ready",
        "classification": trend,
        "ema_alignment": (
            "positive" if ema_20 > ema_50
            else "negative" if ema_20 < ema_50
            else "neutral"
        )
    }

def detect_swing_points(candles, window=3):
    if window < 1:
        raise ValueError("Window must be positive")

    if len(candles) < (window * 2 + 1):
        return {
            "status": "insufficient_data",
            "swing_highs": [],
            "swing_lows": []
        }

    highs = [
        float(candle["high"])
        for candle in candles
    ]

    lows = [
        float(candle["low"])
        for candle in candles
    ]

    swing_highs = []
    swing_lows = []

    for index in range(
        window,
        len(candles) - window
    ):
        current_high = highs[index]
        current_low = lows[index]

        left_highs = highs[index-window:index]
        right_highs = highs[index+1:index+window+1]

        left_lows = lows[index-window:index]
        right_lows = lows[index+1:index+window+1]

        if (
            current_high > max(left_highs)
            and current_high > max(right_highs)
        ):
            swing_highs.append({
                "index": index,
                "timestamp": candles[index]["timestamp"],
                "price": current_high
            })

        if (
            current_low < min(left_lows)
            and current_low < min(right_lows)
        ):
            swing_lows.append({
                "index": index,
                "timestamp": candles[index]["timestamp"],
                "price": current_low
            })

    return {
        "status": "ready",
        "swing_highs": swing_highs,
        "swing_lows": swing_lows
    }


def classify_structure(swings):
    if swings["status"] != "ready":
        return {
            "status": "insufficient_data",
            "classification": "unknown"
        }

    highs = swings["swing_highs"]
    lows = swings["swing_lows"]

    if len(highs) < 2 or len(lows) < 2:
        return {
            "status": "insufficient_swings",
            "classification": "unknown"
        }

    higher_high = highs[-1]["price"] > highs[-2]["price"]
    higher_low = lows[-1]["price"] > lows[-2]["price"]

    lower_high = highs[-1]["price"] < highs[-2]["price"]
    lower_low = lows[-1]["price"] < lows[-2]["price"]

    if higher_high and higher_low:
        classification = "higher_high_higher_low"

    elif lower_high and lower_low:
        classification = "lower_high_lower_low"

    else:
        classification = "mixed_structure"

    return {
        "status": "ready",
        "classification": classification,
        "last_swing_high": highs[-1],
        "last_swing_low": lows[-1]
    }

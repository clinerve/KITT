from app.intelligence.indicators import (
    calculate_indicators,
    calculate_atr
)

from app.intelligence.trend import (
    classify_trend
)

from app.intelligence.structure import (
    detect_swing_points,
    classify_structure
)

from app.intelligence.regime import (
    classify_market_regime
)

import pandas as pd


def analyze_market(
    candles,
    symbol,
    timeframe
):
    if len(candles) < 100:
        return {
            "status": "insufficient_data",
            "symbol": symbol,
            "timeframe": timeframe,
            "required_candles": 100,
            "available_candles": len(candles)
        }

    data = pd.DataFrame(candles)

    data = data.sort_values(
        "timestamp"
    ).reset_index(drop=True)

    indicators = calculate_indicators(
        data.to_dict("records")
    )

    if indicators["status"] != "ready":
        return {
            "status": "insufficient_data",
            "symbol": symbol,
            "timeframe": timeframe
        }

    trend = classify_trend(indicators)

    swings = detect_swing_points(
        data.to_dict("records")
    )

    structure = classify_structure(swings)

    atr_series = calculate_atr(data, 14)

    regime = classify_market_regime(
        indicators,
        atr_series.dropna().tolist()
    )

    return {
        "status": "analyzed",
        "symbol": symbol,
        "timeframe": timeframe,
        "candles_analyzed": len(data),
        "latest_timestamp": indicators[
            "indicator_timestamp"
        ],
        "indicators": indicators,
        "trend": trend,
        "market_structure": structure,
        "swings": swings,
        "market_regime": regime
    }

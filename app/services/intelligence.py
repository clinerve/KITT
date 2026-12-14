from app.intelligence.data_access import (
    load_candles,
    validate_dataset_integrity
)

from app.intelligence.engine import analyze_market


def run_market_analysis(
    symbol,
    timeframe,
    limit=500,
    source=None,
    closed_only=True,
):
    dataset = load_candles(
        symbol=symbol,
        timeframe=timeframe,
        limit=limit,
        source=source,
        closed_only=closed_only,
    )

    candles = dataset["candles"]

    if not candles:
        return {
            "status": "no_data",
            "symbol": symbol,
            "timeframe": timeframe,
            "source": dataset["source"],
            "message": "No historical data available."
        }

    integrity = validate_dataset_integrity(
        candles
    )

    if not integrity["valid"]:
        return {
            "status": "data_quality_error",
            "symbol": symbol,
            "timeframe": timeframe,
            "source": dataset["source"],
            "errors": integrity["errors"][:50]
        }

    result = analyze_market(
        candles=candles,
        symbol=symbol,
        timeframe=timeframe
    )

    result["source"] = dataset["source"]

    result["data_quality"] = {
        "status": "passed",
        "candles_checked": len(candles)
    }

    return result

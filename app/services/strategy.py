from app.intelligence.data_access import (
    load_candles,
    validate_dataset_integrity,
)

from app.intelligence.strategy import evaluate_strategy


def get_strategy_analysis(
    symbol: str,
    timeframe: str,
    limit: int = 500,
    source: str | None = None,
) -> dict:
    dataset = load_candles(
        symbol=symbol,
        timeframe=timeframe,
        limit=limit,
        source=source,
    )

    candles = dataset["candles"]

    if not candles:
        return {
            "status": "no_data",
            "symbol": symbol,
            "timeframe": timeframe,
            "source": dataset["source"],
            "signal": "no_signal",
            "reason": "No historical candles were found.",
            "execution_enabled": False,
        }

    integrity = validate_dataset_integrity(candles)

    if not integrity["valid"]:
        return {
            "status": "data_quality_error",
            "symbol": symbol,
            "timeframe": timeframe,
            "source": dataset["source"],
            "signal": "no_signal",
            "errors": integrity["errors"][:50],
            "execution_enabled": False,
        }

    result = evaluate_strategy(candles)

    result["symbol"] = symbol
    result["timeframe"] = timeframe
    result["source"] = dataset["source"]
    result["candle_count"] = len(candles)

    result["data_quality"] = {
        "status": "passed",
        "candles_checked": len(candles),
    }

    return result

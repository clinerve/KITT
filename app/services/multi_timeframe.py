
from __future__ import annotations

from app.intelligence.multi_timeframe import analyse_multi_timeframe
from app.services.market_data import get_market_data


def get_multi_timeframe_analysis(
    symbol: str,
    timeframes: tuple[str, ...] = ("H1", "H4", "D1"),
    limit: int = 300,
    closed_only: bool = False,
    source: str | None = None,
    through_timestamp: str | None = None,
) -> dict:
    symbol = symbol.upper()
    allowed_symbols = {"EURUSD", "XAUUSD"}
    allowed_timeframes = {"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"}

    if symbol not in allowed_symbols:
        raise ValueError("Unsupported symbol.")

    if not timeframes or any(
        timeframe.upper() not in allowed_timeframes
        for timeframe in timeframes
    ):
        raise ValueError("One or more timeframes are unsupported.")

    limit = max(30, min(int(limit), 2000))
    normalised = tuple(item.upper() for item in timeframes)

    market_data = {}
    for timeframe in normalised:
        market_data[timeframe] = get_market_data(
            symbol=symbol,
            timeframe=timeframe,
            limit=limit,
            closed_only=closed_only,
            source=source,
            through_timestamp=through_timestamp,
        )

    result = analyse_multi_timeframe(
        market_data=market_data,
        timeframes=normalised,
    )

    result["symbol"] = symbol
    result["requested_limit"] = limit
    result["source"] = source
    result["through_timestamp"] = through_timestamp
    return result

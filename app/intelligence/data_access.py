from app.db.database import get_connection


def load_candles(
    symbol,
    timeframe,
    limit=500,
    source=None,
    closed_only=True,
):
    with get_connection() as connection:

        sources = connection.execute(
            """
            SELECT DISTINCT source
            FROM market_candles
            WHERE symbol = ?
            AND timeframe = ?
            ORDER BY source
            """,
            (symbol, timeframe)
        ).fetchall()

        available_sources = [
            row["source"] for row in sources
        ]

        if source is None and len(available_sources) > 1:
            raise ValueError(
                "Multiple data sources exist. "
                "Specify one source explicitly."
            )

        if source is None and len(available_sources) == 1:
            source = available_sources[0]

        if source is None:
            return {
                "candles": [],
                "source": None,
                "available_sources": []
            }

        if source not in available_sources:
            raise ValueError(
                f"Unknown data source: {source}"
            )

        finality_filter = "AND is_closed = 1" if closed_only else ""
        rows = connection.execute(
            f"""
            SELECT
                symbol,
                timeframe,
                timestamp,
                open,
                high,
                low,
                close,
                volume,
                source
            FROM market_candles
            WHERE symbol = ?
            AND timeframe = ?
            AND source = ?
            {finality_filter}
            ORDER BY timestamp DESC
            LIMIT ?
            """,
            (symbol, timeframe, source, limit)
        ).fetchall()

    candles = [
        dict(row)
        for row in reversed(rows)
    ]

    return {
        "candles": candles,
        "source": source,
        "available_sources": available_sources
    }


def validate_dataset_integrity(candles):
    errors = []

    previous_timestamp = None

    for index, candle in enumerate(candles):

        timestamp = candle["timestamp"]

        if (
            previous_timestamp is not None
            and timestamp <= previous_timestamp
        ):
            errors.append(
                f"Timestamp ordering issue at row {index}"
            )

        previous_timestamp = timestamp

        open_price = float(candle["open"])
        high_price = float(candle["high"])
        low_price = float(candle["low"])
        close_price = float(candle["close"])

        if high_price < max(
            open_price,
            low_price,
            close_price
        ):
            errors.append(
                f"Invalid high at row {index}"
            )

        if low_price > min(
            open_price,
            high_price,
            close_price
        ):
            errors.append(
                f"Invalid low at row {index}"
            )

    return {
        "valid": len(errors) == 0,
        "errors": errors
    }

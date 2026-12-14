from datetime import datetime, timezone

from app.db.database import get_connection
from app.data.importer import read_csv_candles


def import_market_csv(
    content,
    symbol,
    timeframe,
    source
):
    report = read_csv_candles(
        content=content,
        symbol=symbol,
        timeframe=timeframe,
        source=source
    )

    inserted = 0
    duplicates = 0
    revised = 0

    with get_connection() as connection:

        for candle in report["valid_candles"]:
            existing = connection.execute(
                """
                SELECT 1 FROM market_candles
                WHERE symbol = ? AND timeframe = ? AND timestamp = ? AND source = ?
                """,
                (candle["symbol"], candle["timeframe"], candle["timestamp"], candle["source"]),
            ).fetchone()
            incoming_closed = None if candle.get("is_closed") is None else int(bool(candle["is_closed"]))

            cursor = connection.execute(
                """
                INSERT INTO market_candles (
                    symbol,
                    timeframe,
                    timestamp,
                    open,
                    high,
                    low,
                    close,
                    volume,
                    source,
                    created_at,
                    is_closed
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(
                    symbol,
                    timeframe,
                    timestamp,
                    source
                ) DO UPDATE SET
                    open = excluded.open,
                    high = excluded.high,
                    low = excluded.low,
                    close = excluded.close,
                    volume = excluded.volume,
                    is_closed = COALESCE(excluded.is_closed, market_candles.is_closed)
                WHERE
                    market_candles.open IS NOT excluded.open OR
                    market_candles.high IS NOT excluded.high OR
                    market_candles.low IS NOT excluded.low OR
                    market_candles.close IS NOT excluded.close OR
                    market_candles.volume IS NOT excluded.volume OR
                    (excluded.is_closed IS NOT NULL AND market_candles.is_closed IS NOT excluded.is_closed)
                """,
                (
                    candle["symbol"],
                    candle["timeframe"],
                    candle["timestamp"],
                    candle["open"],
                    candle["high"],
                    candle["low"],
                    candle["close"],
                    candle["volume"],
                    candle["source"],
                    datetime.now(timezone.utc).isoformat(),
                    incoming_closed
                )
            )

            if cursor.rowcount:
                if existing:
                    revised += 1
                else:
                    inserted += 1
            else:
                duplicates += 1

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "source": source,
        "total_rows": report["total_rows"],
        "inserted": inserted,
        "revised": revised,
        "duplicates": duplicates,
        "rejected": len(report["rejected_rows"]),
        "rejected_details": report["rejected_rows"][:50]
    }


def get_market_data(
    symbol,
    timeframe,
    limit=500,
    closed_only=False,
    source=None,
    through_timestamp=None,
):
    if through_timestamp is not None and (not isinstance(through_timestamp, str) or not through_timestamp.strip()):
        raise ValueError("Candle cutoff timestamp must be a non-empty string.")
    with get_connection() as connection:
        finality_filter = "AND is_closed = 1" if closed_only else ""
        source_filter = "AND source = ?" if source is not None else ""
        cutoff_filter = "AND timestamp <= ?" if through_timestamp is not None else ""
        parameters = [symbol, timeframe]
        if source is not None:
            parameters.append(source)
        if through_timestamp is not None:
            parameters.append(through_timestamp)
        parameters.append(limit)
        rows = connection.execute(
            f"""
            SELECT *
            FROM market_candles
            WHERE symbol = ?
            AND timeframe = ?
            {source_filter}
            {cutoff_filter}
            {finality_filter}
            ORDER BY timestamp DESC
            LIMIT ?
            """,
            parameters
        ).fetchall()

    return [dict(row) for row in reversed(rows)]


def get_market_data_summary():
    with get_connection() as connection:

        rows = connection.execute(
            """
            SELECT
                symbol,
                timeframe,
                source,
                COUNT(*) AS candle_count,
                MIN(timestamp) AS first_timestamp,
                MAX(timestamp) AS last_timestamp
            FROM market_candles
            GROUP BY symbol, timeframe, source
            ORDER BY symbol, timeframe
            """
        ).fetchall()

    return {
        "datasets": [dict(row) for row in rows],
        "dataset_count": len(rows)
    }


def get_market_data_coverage(timeframe: str = "M5", limit_per_source: int = 20000) -> dict:
    """Report closed-candle coverage independently for each instrument and source."""
    from app.services.data_quality import inspect_candles

    timeframe = str(timeframe).strip().upper()
    if timeframe not in {"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"}:
        raise ValueError("Unsupported market-data timeframe.")
    if isinstance(limit_per_source, bool) or not isinstance(limit_per_source, int) or not 100 <= limit_per_source <= 20000:
        raise ValueError("limit_per_source must be between 100 and 20000.")

    with get_connection() as connection:
        groups = connection.execute("""
            SELECT symbol, timeframe, source, COUNT(*) AS total_closed_candles,
                   MIN(timestamp) AS first_timestamp, MAX(timestamp) AS last_timestamp
            FROM market_candles
            WHERE symbol IN ('XAUUSD', 'EURUSD')
              AND timeframe = ? AND is_closed = 1
            GROUP BY symbol, timeframe, source
            ORDER BY symbol, source
        """, (timeframe,)).fetchall()

        datasets = []
        for group in groups:
            rows = connection.execute("""
                SELECT symbol, timeframe, timestamp, open, high, low, close,
                       volume, source, is_closed
                FROM market_candles
                WHERE symbol = ? AND timeframe = ? AND source = ? AND is_closed = 1
                ORDER BY timestamp ASC
                LIMIT ?
            """, (group["symbol"], timeframe, group["source"], limit_per_source)).fetchall()
            candles = [dict(row) for row in rows]
            version = None
            version_table = connection.execute("""
                SELECT 1 FROM sqlite_master
                WHERE type = 'table' AND name = 'research_dataset_versions'
            """).fetchone()
            if version_table:
                version_row = connection.execute("""
                    SELECT dataset_version_id, dataset_fingerprint, provenance_fingerprint,
                           snapshot_fingerprint, row_count, first_timestamp, last_timestamp
                    FROM research_dataset_versions
                    WHERE symbol = ? AND timeframe = ? AND source_label = ?
                    ORDER BY created_at DESC, dataset_version_id DESC LIMIT 1
                """, (group["symbol"], timeframe, group["source"])).fetchone()
                version = dict(version_row) if version_row else None

            quality = inspect_candles(candles, timeframe, check_staleness=False)
            total = int(group["total_closed_candles"])
            datasets.append({
                "symbol": group["symbol"],
                "timeframe": timeframe,
                "source": group["source"],
                "total_closed_candles": total,
                "inspected_candles": len(candles),
                "truncated": total > len(candles),
                "first_timestamp": group["first_timestamp"],
                "last_timestamp": group["last_timestamp"],
                "dataset_version": version,
                "quality": quality,
                "chronological_integrity": (
                    not quality["out_of_order"]
                    and quality["duplicate_count"] == 0
                    and quality["malformed_count"] == 0
                    and quality["future_timestamp_count"] == 0
                ),
            })

    return {
        "status": "available" if datasets else "no_data",
        "timeframe": timeframe,
        "instruments": ["XAUUSD", "EURUSD"],
        "source_isolation": True,
        "closed_candles_only": True,
        "execution_enabled": False,
        "datasets": datasets,
        "dataset_count": len(datasets),
        "missing_instruments": [
            symbol for symbol in ("XAUUSD", "EURUSD")
            if not any(item["symbol"] == symbol for item in datasets)
        ],
        "note": (
            "Coverage is reported per instrument, timeframe and exact source. "
            "Different broker/account sources are never merged. Gap counts are "
            "diagnostic and must be interpreted against market-session closures."
        ),
    }

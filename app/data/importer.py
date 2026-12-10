import csv
import io
import re

from app.data.validator import (
    validate_candle,
    normalize_timestamp
)


def normalize_header(header):
    return re.sub(
        r"[^a-z0-9]",
        "",
        header.lower()
    )


def parse_number(value, optional=False):
    if value is None or value.strip() == "":
        if optional:
            return None

        raise ValueError("Missing numeric value")

    return float(value.replace(",", "."))


def read_csv_candles(
    content,
    symbol,
    timeframe,
    source
):
    text = content.decode("utf-8-sig") if isinstance(content, (bytes, bytearray)) else str(content).lstrip(chr(65279))

    sample = text[:4096]

    try:
        dialect = csv.Sniffer().sniff(
            sample,
            delimiters=",;\t"
        )
    except csv.Error:
        dialect = csv.excel

    reader = csv.DictReader(
        io.StringIO(text),
        dialect=dialect
    )

    if not reader.fieldnames:
        raise ValueError("CSV has no header")

    header_map = {
        normalize_header(name): name
        for name in reader.fieldnames
    }

    def find_column(*names):
        for name in names:
            if name in header_map:
                return header_map[name]

        return None

    timestamp_column = find_column(
        "timestamp",
        "datetime",
        "time"
    )

    date_column = find_column("date")
    time_column = find_column("time")

    open_column = find_column("open")
    high_column = find_column("high")
    low_column = find_column("low")
    close_column = find_column("close")

    volume_column = find_column(
        "tickvol",
        "tickvolume",
        "volume",
        "vol"
    )
    closed_column = find_column("isclosed", "closed", "isfinal", "final")

    def parse_closed(value):
        if value is None or value.strip() == "":
            return None
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "closed", "final"}:
            return True
        if normalized in {"false", "0", "no", "open", "forming"}:
            return False
        raise ValueError("Invalid is_closed value")

    required = [
        open_column,
        high_column,
        low_column,
        close_column
    ]

    if not all(required):
        raise ValueError(
            "CSV must contain Open, High, Low and Close"
        )

    if not timestamp_column and not date_column:
        raise ValueError(
            "CSV must contain a timestamp or date column"
        )

    if date_column and not time_column and not timestamp_column:
        raise ValueError(
            "Separate date column requires a time column"
        )

    valid_candles = []
    rejected_rows = []

    for row_number, row in enumerate(reader, start=2):
        try:
            if timestamp_column:
                raw_timestamp = row[timestamp_column].strip()
            else:
                raw_timestamp = (
                    row[date_column].strip()
                    + " "
                    + row[time_column].strip()
                )

            if len(raw_timestamp) == 16:
                raw_timestamp += ":00"

            if "T" not in raw_timestamp:
                from datetime import datetime, timezone

                parsed = datetime.strptime(
                    raw_timestamp,
                    "%Y.%m.%d %H:%M:%S"
                )

                # MT5 exports commonly use broker/server time.
                # Do not silently treat it as UTC.
                raise ValueError(
                    "MT5 date/time requires an explicitly "
                    "confirmed source timezone"
                )

            timestamp = normalize_timestamp(
                raw_timestamp
            )

            candle = {
                "symbol": symbol,
                "timeframe": timeframe,
                "timestamp": timestamp,
                "open": parse_number(row[open_column]),
                "high": parse_number(row[high_column]),
                "low": parse_number(row[low_column]),
                "close": parse_number(row[close_column]),
                "volume": (
                    parse_number(row[volume_column], optional=True)
                    if volume_column else None
                ),
                "source": source,
                "is_closed": parse_closed(row.get(closed_column)) if closed_column else None,
            }

            result = validate_candle(candle)

            if not result["valid"]:
                raise ValueError(
                    "; ".join(result["errors"])
                )

            valid_candles.append(candle)

        except Exception as error:
            rejected_rows.append({
                "row": row_number,
                "reason": str(error)
            })

    return {
        "valid_candles": valid_candles,
        "rejected_rows": rejected_rows,
        "total_rows": (
            len(valid_candles) + len(rejected_rows)
        )
    }

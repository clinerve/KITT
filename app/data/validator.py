from datetime import datetime, timezone


SUPPORTED_SYMBOLS = {"EURUSD", "XAUUSD"}

SUPPORTED_TIMEFRAMES = {
    "M1", "M5", "M15", "M30",
    "H1", "H4", "D1", "W1"
}


def validate_candle(candle):
    errors = []

    symbol = candle.get("symbol")
    timeframe = candle.get("timeframe")

    if symbol not in SUPPORTED_SYMBOLS:
        errors.append("Unsupported instrument")

    if timeframe not in SUPPORTED_TIMEFRAMES:
        errors.append("Unsupported timeframe")

    try:
        timestamp = datetime.fromisoformat(
            candle["timestamp"].replace("Z", "+00:00")
        )

        if timestamp.tzinfo is None:
            errors.append("Timestamp must include timezone")

    except (ValueError, TypeError, KeyError):
        errors.append("Invalid timestamp")

    try:
        open_price = float(candle["open"])
        high_price = float(candle["high"])
        low_price = float(candle["low"])
        close_price = float(candle["close"])

        prices = [
            open_price,
            high_price,
            low_price,
            close_price
        ]

        if any(price <= 0 for price in prices):
            errors.append("Prices must be positive")

        if high_price < max(open_price, close_price, low_price):
            errors.append("Invalid high price")

        if low_price > min(open_price, close_price, high_price):
            errors.append("Invalid low price")

    except (ValueError, TypeError, KeyError):
        errors.append("Invalid OHLC values")

    volume = candle.get("volume")

    if volume is not None:
        try:
            if float(volume) < 0:
                errors.append("Volume cannot be negative")
        except (ValueError, TypeError):
            errors.append("Invalid volume")

    return {
        "valid": len(errors) == 0,
        "errors": errors
    }


def normalize_timestamp(value):
    parsed = datetime.fromisoformat(
        value.replace("Z", "+00:00")
    )

    if parsed.tzinfo is None:
        raise ValueError(
            "Timestamp must have an explicit timezone"
        )

    return parsed.astimezone(
        timezone.utc
    ).isoformat()

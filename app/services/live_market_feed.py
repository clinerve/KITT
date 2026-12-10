
from __future__ import annotations

import csv
import io
import time
from datetime import datetime, timezone
from typing import Any

from app.market_data.providers.registry import get_provider
from app.services.data_quality import inspect_candles
from app.services.feed_monitor import record_feed_result
from app.services.market_data import import_market_csv


SUPPORTED_SYMBOLS = {"EURUSD", "XAUUSD"}
SUPPORTED_TIMEFRAMES = {
    "M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"
}


def _normalise_timestamp(value: Any) -> str:
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(
            float(value), tz=timezone.utc
        ).isoformat()

    text = str(value or "").strip()
    if not text:
        raise ValueError("Candle timestamp is missing.")

    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Invalid candle timestamp: {text}") from exc

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)

    return parsed.astimezone(timezone.utc).isoformat()


def _normalise_closed_state(value: Any) -> bool | None:
    """Preserve explicit provider finality; never infer it from timestamps."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "closed", "final"}:
            return True
        if normalized in {"false", "0", "no", "open", "forming"}:
            return False
    raise ValueError(f"Invalid candle is_closed value: {value!r}")


def _normalise_candles(candles: list[dict]) -> list[dict]:
    result = []

    for index, row in enumerate(candles):
        try:
            item = {
                "timestamp": _normalise_timestamp(row.get("timestamp")),
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(row.get("volume") or 0),
                "is_closed": _normalise_closed_state(row.get("is_closed")),
            }
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(
                f"Invalid provider candle at row {index}: {exc}"
            ) from exc

        if min(
            item["open"], item["high"], item["low"], item["close"]
        ) <= 0:
            raise ValueError(f"Non-positive OHLC value at row {index}.")

        if item["high"] < max(item["open"], item["close"], item["low"]):
            raise ValueError(f"Invalid candle high at row {index}.")

        if item["low"] > min(item["open"], item["close"], item["high"]):
            raise ValueError(f"Invalid candle low at row {index}.")

        if item["volume"] < 0:
            raise ValueError(f"Negative volume at row {index}.")

        result.append(item)

    result.sort(key=lambda item: item["timestamp"])

    deduplicated = {}
    for item in result:
        deduplicated[item["timestamp"]] = item

    return list(deduplicated.values())


def _to_csv(candles: list[dict]) -> str:
    output = io.StringIO()
    writer = csv.DictWriter(
        output,
        fieldnames=[
            "timestamp", "open", "high", "low", "close", "volume", "is_closed"
        ],
    )
    writer.writeheader()
    writer.writerows(candles)
    return output.getvalue()


def ingest_market_data(
    symbol: str,
    timeframe: str,
    limit: int = 300,
    provider_name: str = "http_json",
) -> dict:
    symbol = symbol.upper()
    timeframe = timeframe.upper()

    if symbol not in SUPPORTED_SYMBOLS:
        raise ValueError("Unsupported instrument.")

    if timeframe not in SUPPORTED_TIMEFRAMES:
        raise ValueError("Unsupported timeframe.")

    limit = max(30, min(int(limit), 2000))
    started = time.monotonic()
    provider = get_provider(provider_name)

    try:
        raw = provider.fetch_candles(symbol, timeframe, limit)

        if not raw:
            raise ValueError("Provider returned no candle records.")

        candles = _normalise_candles(raw)

        if len(candles) < 30:
            raise ValueError(
                "At least 30 valid candles are required for ingestion."
            )

        quality = inspect_candles(candles, timeframe)

        if quality["status"] == "failed":
            raise ValueError(
                "Candle validation failed: "
                + "; ".join(quality["errors"][:5])
            )

        csv_content = _to_csv(candles)

        import_result = import_market_csv(
            content=csv_content,
            symbol=symbol,
            timeframe=timeframe,
            source=f"provider:{provider_name}",
        )

        duration_ms = int((time.monotonic() - started) * 1000)
        latest_timestamp = candles[-1]["timestamp"]

        status = (
            "warning"
            if quality["warnings"]
            else "healthy"
        )

        record_feed_result(
            provider=provider_name,
            symbol=symbol,
            timeframe=timeframe,
            status=status,
            received_count=len(candles),
            latest_timestamp=latest_timestamp,
            duration_ms=duration_ms,
            message="Market-data ingestion completed.",
            details={
                "quality": quality,
                "import_result": (
                    import_result if isinstance(import_result, dict) else str(import_result)
                ),
            },
        )

        return {
            "status": status,
            "provider": provider_name,
            "symbol": symbol,
            "timeframe": timeframe,
            "received_candles": len(candles),
            "latest_timestamp": latest_timestamp,
            "duration_ms": duration_ms,
            "quality": quality,
            "import_result": import_result,
        }

    except Exception as exc:
        duration_ms = int((time.monotonic() - started) * 1000)

        record_feed_result(
            provider=provider_name,
            symbol=symbol,
            timeframe=timeframe,
            status="failed",
            duration_ms=duration_ms,
            message=str(exc)[:500],
        )
        raise

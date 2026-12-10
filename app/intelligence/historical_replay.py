from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from math import isfinite
from typing import Any

from app.intelligence.dataset_provenance import build_dataset_provenance


REPLAY_ENGINE_VERSION = "1.0.0"
SUPPORTED_SYMBOLS = {"EURUSD", "XAUUSD"}
SUPPORTED_TIMEFRAMES = {"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"}


def _parse_timestamp(value: Any) -> datetime:
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ValueError("Every replay candle requires a valid ISO timestamp.") from exc
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


def _validate_candles(candles: list[dict], symbol: str, timeframe: str, source: str) -> list[datetime]:
    if symbol not in SUPPORTED_SYMBOLS:
        raise ValueError("Unsupported replay instrument.")
    if timeframe not in SUPPORTED_TIMEFRAMES:
        raise ValueError("Unsupported replay timeframe.")
    if not isinstance(source, str) or not source.strip():
        raise ValueError("A single historical data source is required.")
    if not isinstance(candles, list) or len(candles) < 30:
        raise ValueError("At least 30 historical candles are required for replay.")
    timestamps = []
    previous = None
    sources = set()
    for index, candle in enumerate(candles):
        if not isinstance(candle, dict):
            raise ValueError(f"Candle {index} must be an object.")
        timestamp = _parse_timestamp(candle.get("timestamp"))
        if previous is not None and timestamp <= previous:
            raise ValueError("Replay candles must have unique, strictly increasing timestamps.")
        previous = timestamp
        timestamps.append(timestamp)
        try:
            opening, high, low, close = (float(candle[key]) for key in ("open", "high", "low", "close"))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Candle {index} has invalid OHLC values.") from exc
        if not all(isfinite(value) and value > 0 for value in (opening, high, low, close)):
            raise ValueError(f"Candle {index} contains non-finite or non-positive prices.")
        if high < max(opening, close, low) or low > min(opening, close, high):
            raise ValueError(f"Candle {index} has inconsistent OHLC bounds.")
        candle_source = candle.get("source")
        if candle_source is not None and str(candle_source).strip():
            sources.add(str(candle_source).strip())
    if len(sources) > 1 or (sources and source.strip() not in sources):
        raise ValueError("Replay dataset source metadata is inconsistent.")
    return timestamps


def _fingerprint(candles: list[dict], symbol: str, timeframe: str, source: str) -> str:
    rows = [
        [str(candle["timestamp"]), float(candle["open"]), float(candle["high"]),
         float(candle["low"]), float(candle["close"]), candle.get("volume")]
        for candle in candles
    ]
    encoded = json.dumps(
        {"symbol": symbol, "timeframe": timeframe, "source": source, "candles": rows},
        sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def build_replay_manifest(
    candles: list[dict],
    symbol: str,
    timeframe: str,
    source: str,
    training_fraction: float = 0.60,
    validation_fraction: float = 0.20,
    warmup_candles: int = 50,
) -> dict:
    symbol = str(symbol).upper().strip()
    timeframe = str(timeframe).upper().strip()
    source = str(source).strip() if source is not None else source
    if not isinstance(training_fraction, (int, float)) or isinstance(training_fraction, bool):
        raise ValueError("training_fraction must be numeric.")
    if not isinstance(validation_fraction, (int, float)) or isinstance(validation_fraction, bool):
        raise ValueError("validation_fraction must be numeric.")
    if not 0.50 <= training_fraction <= 0.80 or not 0.10 <= validation_fraction <= 0.30:
        raise ValueError("Split fractions are outside the supported ranges.")
    if training_fraction + validation_fraction >= 0.95:
        raise ValueError("Training and validation fractions must leave at least 5% for testing.")
    if isinstance(warmup_candles, bool) or not isinstance(warmup_candles, int) or warmup_candles < 1:
        raise ValueError("warmup_candles must be a positive integer.")

    timestamps = _validate_candles(candles, symbol, timeframe, source)
    count = len(candles)
    training_end = int(count * training_fraction)
    validation_end = training_end + int(count * validation_fraction)
    if training_end <= warmup_candles or validation_end >= count:
        raise ValueError("Dataset is too small for the requested splits and warm-up context.")

    definitions = [
        ("training", 0, training_end),
        ("validation", training_end, validation_end),
        ("test", validation_end, count),
    ]
    partitions = {}
    for name, start, end in definitions:
        partitions[name] = {
            "start_index": start,
            "end_index_exclusive": end,
            "candle_count": end - start,
            "period_start": timestamps[start].isoformat(),
            "period_end": timestamps[end - 1].isoformat(),
            "warmup_start_index": max(0, start - warmup_candles),
            "warmup_candles": min(warmup_candles, start),
            "scored_start_index": start,
            "scored_end_index_exclusive": end,
        }

    dataset_fingerprint = _fingerprint(candles, symbol, timeframe, source)
    provenance = build_dataset_provenance(candles, symbol, timeframe, source, dataset_fingerprint)

    return {
        "engine_version": REPLAY_ENGINE_VERSION,
        "status": "ready",
        "symbol": symbol,
        "timeframe": timeframe,
        "source": source,
        "dataset_fingerprint": dataset_fingerprint,
        "provenance": provenance,
        "dataset": {
            "candle_count": count,
            "period_start": timestamps[0].isoformat(),
            "period_end": timestamps[-1].isoformat(),
        },
        "split": {
            "training_fraction": training_fraction,
            "validation_fraction": validation_fraction,
            "test_fraction": round(1 - training_fraction - validation_fraction, 6),
            "warmup_candles": warmup_candles,
            "partitions": partitions,
        },
        "integrity": {
            "valid": True,
            "strictly_increasing_timestamps": True,
            "ohlc_validated": True,
            "single_source": True,
        },
        "leakage_controls": {
            "chronological_split": True,
            "partition_ranges_are_disjoint": True,
            "future_candles_exposed_to_replay_step": False,
            "warmup_context_is_not_scored": True,
            "random_shuffling": False,
        },
        "execution_enabled": False,
    }


def build_replay_step(
    candles: list[dict],
    manifest: dict,
    partition: str,
    cursor: int,
    lookback: int = 100,
) -> dict:
    partitions = (manifest.get("split") or {}).get("partitions") or {}
    if partition not in partitions:
        raise ValueError("Unknown replay partition.")
    if isinstance(cursor, bool) or not isinstance(cursor, int):
        raise ValueError("Replay cursor must be an integer.")
    if isinstance(lookback, bool) or not isinstance(lookback, int) or not 1 <= lookback <= 500:
        raise ValueError("lookback must be between 1 and 500.")
    section = partitions[partition]
    start = section["start_index"]
    end = section["end_index_exclusive"]
    if not start <= cursor < end:
        raise ValueError("Replay cursor is outside the selected partition.")
    context_start = max(section["warmup_start_index"], cursor - lookback + 1)
    visible = [dict(item) for item in candles[context_start:cursor + 1]]
    current = dict(candles[cursor])
    next_cursor = cursor + 1
    return {
        "status": "ready",
        "partition": partition,
        "cursor": cursor,
        "partition_start_index": start,
        "partition_end_index_exclusive": end,
        "current_candle": current,
        "context_candles": visible,
        "context_count": len(visible),
        "next_cursor": next_cursor if next_cursor < end else None,
        "has_next": next_cursor < end,
        "has_previous": cursor > start,
        "scored_candle_count": cursor - start + 1,
        "future_data_exposed": False,
        "execution_enabled": False,
    }

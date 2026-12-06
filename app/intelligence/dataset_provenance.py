from __future__ import annotations

from hashlib import sha256
import json
from typing import Any


PROVENANCE_SCHEMA_VERSION = "1.0.0"
NORMALIZATION_VERSION = "1.0.0"


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def build_dataset_provenance(candles: list[dict], symbol: str, timeframe: str, source: str, dataset_fingerprint: str) -> dict:
    """Describe the exact normalized candle snapshot; not proof of original vendor/file."""
    if not isinstance(candles, list) or not candles:
        raise ValueError("Dataset provenance requires non-empty candle rows.")
    if not isinstance(dataset_fingerprint, str) or len(dataset_fingerprint) != 64:
        raise ValueError("A SHA-256 dataset fingerprint is required.")
    sources = {str(row.get("source")).strip() for row in candles if isinstance(row, dict) and row.get("source") is not None}
    # Candle rows must agree with one another, but the provenance source label
    # is caller-supplied metadata and may intentionally differ from row labels.
    # Keep the mismatch guard for mixed-source datasets; do not treat a label
    # change as proof that the normalized candle snapshot is invalid.
    if len(sources) > 1:
        raise ValueError("Dataset provenance contains inconsistent candle source metadata.")
    normalized_rows = []
    for index, row in enumerate(candles):
        if not isinstance(row, dict):
            raise ValueError(f"Dataset provenance row {index} must be an object.")
        normalized_rows.append({
            "timestamp": str(row.get("timestamp")),
            "open": float(row["open"]), "high": float(row["high"]),
            "low": float(row["low"]), "close": float(row["close"]),
            "volume": row.get("volume"),
        })
    content_fingerprint = sha256(_canonical({
        "symbol": symbol, "timeframe": timeframe, "source": source,
        "rows": normalized_rows,
    }).encode("utf-8")).hexdigest()
    lineage = {
        "schema_version": PROVENANCE_SCHEMA_VERSION,
        "normalization_version": NORMALIZATION_VERSION,
        "symbol": symbol, "timeframe": timeframe, "source_label": str(source),
        "row_count": len(candles),
        "first_timestamp": str(candles[0].get("timestamp")),
        "last_timestamp": str(candles[-1].get("timestamp")),
        "dataset_fingerprint": dataset_fingerprint,
        "normalized_content_fingerprint": content_fingerprint,
        "ordering": "ascending_timestamp",
        "fields_in_fingerprint": ["timestamp", "open", "high", "low", "close", "volume"],
        "transformations": [
            "CSV fields parsed into normalized candle records at import",
            "rows ordered chronologically for replay",
            "research uses the selected symbol, timeframe and source snapshot",
        ],
        "known_gaps": [
            "Original uploaded file bytes and checksum are not retained by the current importer.",
            "Source label is user-supplied metadata, not independently verified provider identity.",
            "No upstream vendor revision identifier is available in the current market-data schema.",
        ],
    }
    lineage["provenance_fingerprint"] = sha256(_canonical(lineage).encode("utf-8")).hexdigest()
    return lineage

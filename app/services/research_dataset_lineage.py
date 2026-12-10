from __future__ import annotations

from app.intelligence.dataset_provenance import build_dataset_provenance
from app.intelligence.historical_replay import _fingerprint, _parse_timestamp
from app.services.dataset_versions import get_dataset_version


def validate_experiment_dataset_lineage(report: dict) -> dict:
    ref = report.get("dataset_version")
    if ref is None:
        return {"versioned": False, "status": "legacy_unversioned"}
    if not isinstance(ref, dict) or not isinstance(ref.get("dataset_version_id"), str):
        raise ValueError("Versioned experiment requires a valid dataset_version_id.")
    version = get_dataset_version(ref["dataset_version_id"])
    if version is None:
        raise ValueError("Referenced dataset version does not exist.")
    candles = version["candles"]
    symbol = str(report.get("symbol", "")).upper().strip()
    timeframe = str(report.get("timeframe", "")).upper().strip()
    source = str(report.get("source", "")).strip()
    if (symbol, timeframe, source) != (version["symbol"], version["timeframe"], version["source_label"]):
        raise ValueError("Experiment symbol, timeframe or source does not match its dataset version.")
    fingerprint = _fingerprint(candles, symbol, timeframe, source)
    if fingerprint != version["dataset_fingerprint"] or report.get("dataset_fingerprint") != fingerprint:
        raise ValueError("Experiment dataset fingerprint does not match its frozen snapshot.")
    provenance = build_dataset_provenance(candles, symbol, timeframe, source, fingerprint)
    if provenance != version["provenance"] or report.get("dataset_provenance") != provenance:
        raise ValueError("Experiment provenance does not match its immutable dataset version.")
    for field in ("dataset_fingerprint", "provenance_fingerprint", "snapshot_fingerprint"):
        if ref.get(field) != version[field]:
            raise ValueError(f"Experiment dataset version {field} does not match the registry.")
    dataset = report.get("dataset")
    if not isinstance(dataset, dict) or dataset.get("candle_count") != len(candles):
        raise ValueError("Experiment dataset row count does not match its version.")
    if (dataset.get("period_start") != _parse_timestamp(candles[0]["timestamp"]).isoformat()
            or dataset.get("period_end") != _parse_timestamp(candles[-1]["timestamp"]).isoformat()):
        raise ValueError("Experiment dataset period does not match its version.")
    split = report.get("split")
    partitions = split.get("partitions") if isinstance(split, dict) else None
    if not isinstance(partitions, dict):
        raise ValueError("Versioned experiment is missing partition boundaries.")
    ranges = []
    count = len(candles)
    for name in ("training", "validation", "test"):
        section = partitions.get(name)
        if not isinstance(section, dict):
            raise ValueError(f"Versioned experiment is missing the {name} partition.")
        start, end = section.get("start_index"), section.get("end_index_exclusive")
        if (isinstance(start, bool) or not isinstance(start, int)
                or isinstance(end, bool) or not isinstance(end, int)
                or not 0 <= start < end <= count):
            raise ValueError(f"{name} partition boundaries are outside the frozen dataset.")
        if section.get("candle_count") != end - start:
            raise ValueError(f"{name} partition candle count is inconsistent.")
        if (section.get("period_start") != _parse_timestamp(candles[start]["timestamp"]).isoformat()
                or section.get("period_end") != _parse_timestamp(candles[end - 1]["timestamp"]).isoformat()):
            raise ValueError(f"{name} partition timestamps are inconsistent.")
        ranges.append((start, end))
    if ranges != [(0, ranges[0][1]), (ranges[0][1], ranges[1][1]), (ranges[1][1], count)]:
        raise ValueError("Experiment partitions must be contiguous, chronological and cover the frozen dataset.")
    return {"versioned": True, "status": "verified", "dataset_version_id": ref["dataset_version_id"],
            "snapshot_fingerprint": version["snapshot_fingerprint"],
            "provenance_fingerprint": version["provenance_fingerprint"]}


def validate_comparison_lineage(baseline: dict, candidate: dict) -> list[str]:
    left = validate_experiment_dataset_lineage(baseline)
    right = validate_experiment_dataset_lineage(candidate)
    if left["versioned"] != right["versioned"]:
        raise ValueError("Cannot compare a versioned experiment with a legacy unversioned experiment.")
    if not left["versioned"]:
        return []
    mismatches = []
    for field in ("dataset_version_id", "snapshot_fingerprint", "provenance_fingerprint"):
        if left.get(field) != right.get(field):
            mismatches.append(field)
    return mismatches

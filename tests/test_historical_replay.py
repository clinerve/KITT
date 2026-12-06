from datetime import datetime, timedelta, timezone
import pytest

from app.intelligence.historical_replay import build_replay_manifest, build_replay_step


def candles(count=200):
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    return [
        {
            "timestamp": (start + timedelta(minutes=index)).isoformat(),
            "open": 1.1, "high": 1.2, "low": 1.0, "close": 1.15,
            "volume": 10, "source": "fixture",
        }
        for index in range(count)
    ]


def manifest(rows=None):
    return build_replay_manifest(rows or candles(), "EURUSD", "M1", "fixture", warmup_candles=20)


def test_manifest_has_disjoint_chronological_partitions():
    result = manifest()
    sections = result["split"]["partitions"]
    train, validation, test = sections["training"], sections["validation"], sections["test"]
    assert train["end_index_exclusive"] == validation["start_index"]
    assert validation["end_index_exclusive"] == test["start_index"]
    assert train["start_index"] == 0
    assert test["end_index_exclusive"] == 200
    assert result["leakage_controls"]["random_shuffling"] is False


def test_manifest_includes_reproducible_dataset_provenance():
    result = manifest()
    provenance = result["provenance"]
    assert provenance["dataset_fingerprint"] == result["dataset_fingerprint"]
    assert provenance["row_count"] == 200
    assert len(provenance["provenance_fingerprint"]) == 64
    assert provenance["ordering"] == "ascending_timestamp"


def test_manifest_fingerprint_is_deterministic():
    rows = candles()
    first = manifest(rows)
    second = manifest(rows)
    assert first["dataset_fingerprint"] == second["dataset_fingerprint"]


def test_replay_step_exposes_only_observed_prefix():
    rows = candles()
    result = build_replay_step(rows, manifest(rows), "validation", 130, lookback=10)
    assert result["current_candle"]["timestamp"] == rows[130]["timestamp"]
    assert len(result["context_candles"]) == 10
    assert result["context_candles"][-1]["timestamp"] == rows[130]["timestamp"]
    assert all(item["timestamp"] <= rows[130]["timestamp"] for item in result["context_candles"])
    assert result["future_data_exposed"] is False


def test_replay_step_cannot_cross_partition_boundary():
    rows = candles()
    result = manifest(rows)
    with pytest.raises(ValueError, match="outside"):
        build_replay_step(rows, result, "training", result["split"]["partitions"]["training"]["end_index_exclusive"])


@pytest.mark.parametrize("mutation", ["duplicate", "reverse", "invalid_high", "nan"])
def test_corrupt_dataset_is_rejected(mutation):
    rows = candles()
    if mutation == "duplicate":
        rows[5]["timestamp"] = rows[4]["timestamp"]
    elif mutation == "reverse":
        rows[3], rows[4] = rows[4], rows[3]
    elif mutation == "invalid_high":
        rows[5]["high"] = 0.9
    else:
        rows[5]["close"] = float("nan")
    with pytest.raises(ValueError):
        manifest(rows)


def test_mixed_sources_are_rejected():
    rows = candles()
    rows[20]["source"] = "other"
    with pytest.raises(ValueError, match="source"):
        manifest(rows)


def test_small_or_invalid_split_is_rejected():
    with pytest.raises(ValueError):
        build_replay_manifest(candles(40), "EURUSD", "M1", "fixture", warmup_candles=50)
    with pytest.raises(ValueError):
        build_replay_manifest(candles(), "EURUSD", "M1", "fixture", training_fraction=0.9)


def test_replay_lookback_is_bounded():
    rows = candles()
    with pytest.raises(ValueError, match="lookback"):
        build_replay_step(rows, manifest(rows), "training", 25, lookback=1000)

import pytest

from app.db import database
from app.intelligence.historical_replay import build_replay_manifest
from app.services import dataset_versions
from app.services.research_dataset_lineage import (
    validate_comparison_lineage,
    validate_experiment_dataset_lineage,
)


def setup_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "kitt.db")


def versioned_report():
    candles = [
        {"timestamp": f"2026-01-{1 + i // 24:02d}T{i % 24:02d}:00:00+00:00",
         "open": 1.1, "high": 1.2, "low": 1.0, "close": 1.15,
         "volume": 100, "source": "fixture"}
        for i in range(120)
    ]
    manifest = build_replay_manifest(candles, "EURUSD", "H1", "fixture", warmup_candles=20)
    version = dataset_versions.persist_dataset_version(candles, "EURUSD", "H1", "fixture", manifest["provenance"])
    return {
        "dataset_fingerprint": manifest["dataset_fingerprint"],
        "dataset_provenance": manifest["provenance"],
        "dataset_version": version,
        "symbol": "EURUSD", "timeframe": "H1", "source": "fixture",
        "dataset": manifest["dataset"], "split": manifest["split"],
    }


def test_versioned_experiment_lineage_is_verified(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    assert validate_experiment_dataset_lineage(versioned_report())["status"] == "verified"


def test_missing_version_and_tampered_partition_are_rejected(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    report = versioned_report()
    report["dataset_version"]["dataset_version_id"] = "f" * 64
    with pytest.raises(ValueError, match="does not exist"):
        validate_experiment_dataset_lineage(report)
    report = versioned_report()
    report["split"]["partitions"]["test"]["end_index_exclusive"] = 999
    with pytest.raises(ValueError, match="outside"):
        validate_experiment_dataset_lineage(report)


def test_market_and_provenance_mismatches_are_rejected(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    report = versioned_report()
    report["symbol"] = "XAUUSD"
    with pytest.raises(ValueError, match="symbol"):
        validate_experiment_dataset_lineage(report)
    report = versioned_report()
    report["dataset_provenance"]["source_label"] = "untrusted"
    with pytest.raises(ValueError, match="provenance"):
        validate_experiment_dataset_lineage(report)


def test_mixed_legacy_and_versioned_comparison_is_rejected(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    report = versioned_report()
    with pytest.raises(ValueError, match="legacy"):
        validate_comparison_lineage(report, {"dataset_fingerprint": "a" * 64})

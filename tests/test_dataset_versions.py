import json

import pytest

from app.db import database
from app.services import dataset_versions


def setup_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "kitt.db")


def candles():
    return [
        {"timestamp": f"2026-01-01T00:{i:02d}:00+00:00",
         "open": 1.1, "high": 1.2, "low": 1.0, "close": 1.15,
         "volume": 10, "source": "fixture"}
        for i in range(4)
    ]


def provenance():
    return {
        "provenance_fingerprint": "a" * 64,
        "dataset_fingerprint": "b" * 64,
        "normalized_content_fingerprint": "c" * 64,
        "schema_version": "1.0.0",
    }


def test_dataset_version_is_immutable_and_idempotent(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    first = dataset_versions.persist_dataset_version(candles(), "EURUSD", "M1", "fixture", provenance())
    second = dataset_versions.persist_dataset_version(candles(), "EURUSD", "M1", "fixture", provenance())
    assert first["dataset_version_id"] == second["dataset_version_id"]
    assert second["deduplicated"] is True
    assert dataset_versions.list_dataset_versions()["count"] == 1


def test_changed_snapshot_creates_new_version(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    first = dataset_versions.persist_dataset_version(candles(), "EURUSD", "M1", "fixture", provenance())
    changed = candles()
    changed[2]["close"] = 1.16
    second = dataset_versions.persist_dataset_version(changed, "EURUSD", "M1", "fixture", provenance())
    assert first["dataset_version_id"] != second["dataset_version_id"]
    assert dataset_versions.list_dataset_versions()["count"] == 2


def test_version_detail_returns_exact_stored_snapshot(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    rows = candles()
    saved = dataset_versions.persist_dataset_version(rows, "EURUSD", "M1", "fixture", provenance())
    loaded = dataset_versions.get_dataset_version(saved["dataset_version_id"])
    assert loaded["candles"] == rows
    assert loaded["snapshot_fingerprint"] == saved["snapshot_fingerprint"]


def test_version_snapshot_is_not_overwritten_by_later_import(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    original = candles()
    saved = dataset_versions.persist_dataset_version(original, "EURUSD", "M1", "fixture", provenance())
    changed = candles()
    changed[0]["close"] = 1.17
    dataset_versions.persist_dataset_version(changed, "EURUSD", "M1", "fixture", provenance())
    loaded = dataset_versions.get_dataset_version(saved["dataset_version_id"])
    assert loaded["candles"] == original


def test_invalid_provenance_is_rejected(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    invalid = provenance()
    invalid["provenance_fingerprint"] = "bad"
    with pytest.raises(ValueError, match="provenance"):
        dataset_versions.persist_dataset_version(candles(), "EURUSD", "M1", "fixture", invalid)

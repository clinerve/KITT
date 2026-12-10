from datetime import datetime, timedelta, timezone

import pytest

from app.intelligence.dataset_provenance import build_dataset_provenance


def rows(count=4):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return [{
        "timestamp": (start + timedelta(minutes=i)).isoformat(),
        "open": 1.1, "high": 1.2, "low": 1.0, "close": 1.15,
        "volume": 10, "source": "fixture",
    } for i in range(count)]


def build(data=None):
    return build_dataset_provenance(data or rows(), "EURUSD", "M1", "fixture", "a" * 64)


def test_provenance_is_deterministic_for_identical_normalized_snapshot():
    assert build() == build()


def test_provenance_changes_when_candle_content_changes():
    original = build()
    changed = rows()
    changed[2]["close"] = 1.16
    assert build(changed)["provenance_fingerprint"] != original["provenance_fingerprint"]


def test_provenance_changes_when_source_label_changes():
    original = build()
    changed = build_dataset_provenance(rows(), "EURUSD", "M1", "other", "a" * 64)
    assert changed["provenance_fingerprint"] != original["provenance_fingerprint"]


def test_provenance_rejects_source_mismatch():
    changed = rows()
    changed[0]["source"] = "other"
    with pytest.raises(ValueError, match="source"):
        build(changed)


def test_provenance_discloses_unavailable_original_file_hash():
    assert any("Original uploaded file" in item for item in build()["known_gaps"])

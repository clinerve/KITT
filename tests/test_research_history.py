import json

import pytest

from app.db import database
from app.services import research_history


def test_research_cycle_persistence_and_lookup(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "kitt.db")
    report = {
        "cycle_id": "cycle-001",
        "symbol": "EURUSD",
        "timeframe": "H1",
        "status": "completed",
        "generated_at": "2026-12-06T00:00:00+00:00",
        "evidence": {"score": 72},
    }

    saved = research_history.persist_research_cycle(report)
    assert saved["persisted"] is True
    assert saved["deduplicated"] is False
    assert saved["integrity"]["status"] == "verified"
    loaded = research_history.get_research_cycle("cycle-001")
    assert {key: value for key, value in loaded.items() if key != "integrity"} == report
    assert loaded["integrity"]["status"] == "verified"
    rows = research_history.list_research_cycles()
    assert len(rows) == 1
    assert rows[0]["symbol"] == "EURUSD"


def test_research_cycle_history_filters_and_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "kitt.db")
    for index, symbol in enumerate(("EURUSD", "XAUUSD", "EURUSD")):
        research_history.persist_research_cycle({
            "cycle_id": f"cycle-{index}",
            "symbol": symbol,
            "timeframe": "H1",
            "status": "completed",
            "generated_at": f"2026-12-06T00:0{index}:00+00:00",
        })

    assert len(research_history.list_research_cycles(symbol="EURUSD")) == 2
    assert len(research_history.list_research_cycles(limit=1)) == 1
    assert research_history.get_research_cycle("missing") is None


def test_invalid_research_cycle_is_rejected():
    with pytest.raises(ValueError, match="required identity fields"):
        research_history.persist_research_cycle({"cycle_id": "incomplete"})


def test_cycle_idempotency_rejects_different_payload(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "kitt.db")
    report = {
        "cycle_id": "cycle-immutable", "symbol": "EURUSD", "timeframe": "H1",
        "status": "completed", "generated_at": "2026-12-06T00:00:00+00:00",
        "evidence": {"score": 50},
    }
    first = research_history.persist_research_cycle(report)
    second = research_history.persist_research_cycle(report)
    assert second["deduplicated"] is True
    assert first["integrity"]["payload_sha256"] == second["integrity"]["payload_sha256"]
    changed = {**report, "evidence": {"score": 90}}
    with pytest.raises(ValueError, match="different report content"):
        research_history.persist_research_cycle(changed)


def test_cycle_detail_detects_payload_tampering(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "kitt.db")
    report = {
        "cycle_id": "cycle-tamper", "symbol": "EURUSD", "timeframe": "H1",
        "status": "completed", "generated_at": "2026-12-06T00:00:00+00:00",
    }
    research_history.persist_research_cycle(report)
    with database.get_connection() as conn:
        conn.execute(
            "UPDATE research_cycles SET payload_json = ? WHERE cycle_id = ?",
            ('{"cycle_id":"tampered"}', "cycle-tamper"),
        )
    with pytest.raises(Exception, match="integrity"):
        research_history.get_research_cycle("cycle-tamper")

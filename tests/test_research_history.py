import json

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

    assert saved == {"persisted": True, "cycle_id": "cycle-001"}
    assert research_history.get_research_cycle("cycle-001") == report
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
    try:
        research_history.persist_research_cycle({"cycle_id": "incomplete"})
    except ValueError as exc:
        assert "required identity fields" in str(exc)
    else:
        raise AssertionError("An incomplete report was persisted.")

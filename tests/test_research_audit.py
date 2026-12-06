import pytest
from concurrent.futures import ThreadPoolExecutor

from app.db import database
from app.services import research_audit, research_experiments


def setup_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "kitt.db")


def report():
    return {
        "dataset_fingerprint": "a" * 64,
        "strategy_version": "1.0",
        "symbol": "EURUSD",
        "timeframe": "H1",
        "evaluation_engine_version": "1.0",
        "backtest_engine_version": "1.0",
        "parameters": {"ema_fast": 20},
        "split": {"training": [0, 60], "validation": [60, 80], "test": [80, 100]},
        "cost_assumptions": {"spread": 1, "slippage": 0.1},
        "partitions": {},
    }


def test_experiment_report_has_integrity_hash_and_audit_event(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    saved = research_experiments.persist_research_experiment(report())
    assert saved["integrity"]["status"] == "verified"
    events = research_audit.list_research_audit_events("research_experiment", saved["experiment_id"])
    assert events["count"] == 1
    assert events["items"][0]["event_type"] == "created"
    assert research_audit.verify_research_audit_chain()["valid"] is True


def test_modified_experiment_report_is_detected(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    saved = research_experiments.persist_research_experiment(report())
    with database.get_connection() as connection:
        connection.execute(
            "UPDATE research_experiments SET report_json = ? WHERE experiment_id = ?",
            ('{"dataset_fingerprint":"' + "b" * 64 + '"}', saved["experiment_id"]),
        )
    with pytest.raises(Exception, match="integrity"):
        research_experiments.get_research_experiment(saved["experiment_id"])


def test_modified_audit_event_breaks_chain(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    saved = research_experiments.persist_research_experiment(report())
    with database.get_connection() as connection:
        connection.execute(
            "UPDATE research_audit_events SET event_json = ? WHERE aggregate_id = ?",
            ('{"event_type":"tampered"}', saved["experiment_id"]),
        )
    with pytest.raises(Exception, match="chain integrity"):
        research_audit.verify_research_audit_chain()


def test_concurrent_audit_appends_preserve_single_chain(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(
            lambda index: research_audit.append_research_audit_event(
                "concurrency_test", str(index), "created", {"index": index}
            ),
            range(24),
        ))
    assert len(results) == 24
    verified = research_audit.verify_research_audit_chain()
    assert verified["valid"] is True
    assert verified["event_count"] == 24

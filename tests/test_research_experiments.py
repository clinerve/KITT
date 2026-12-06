import json

from app.db import database
from app.services import research_experiments


def report():
    return {
        "dataset_fingerprint": "a" * 64,
        "strategy_version": "1.2.0",
        "symbol": "EURUSD",
        "timeframe": "H1",
        "evaluation_engine_version": "1.0.0",
        "backtest_engine_version": "1.0.0",
        "parameters": {"ema_fast": 20, "ema_slow": 50},
        "split": {"training": [0, 60], "validation": [60, 80], "test": [80, 100]},
        "cost_assumptions": {"spread": None, "slippage": None},
        "partitions": {"training": {"trade_count": 3}},
    }


def setup_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "kitt.db")


def test_experiment_persistence_is_idempotent(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    first = research_experiments.persist_research_experiment(report())
    second = research_experiments.persist_research_experiment(report())
    assert first["experiment_id"] == second["experiment_id"]
    assert second["persistence"]["deduplicated"] is True
    assert research_experiments.list_research_experiments()["count"] == 1


def test_experiment_identity_changes_with_strategy_parameters(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    first = research_experiments.persist_research_experiment(report())
    changed = report()
    changed["parameters"]["ema_fast"] = 21
    second = research_experiments.persist_research_experiment(changed)
    assert first["experiment_id"] != second["experiment_id"]
    assert research_experiments.list_research_experiments()["count"] == 2


def test_experiment_detail_round_trip_and_not_found(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    saved = research_experiments.persist_research_experiment(report())
    loaded = research_experiments.get_research_experiment(saved["experiment_id"])
    assert loaded["dataset_fingerprint"] == "a" * 64
    assert loaded["experiment_id"] == saved["experiment_id"]
    assert research_experiments.get_research_experiment("f" * 64) is None


def test_experiment_rejects_invalid_fingerprint_and_filters(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    invalid = report()
    invalid["dataset_fingerprint"] = "bad"
    try:
        research_experiments.persist_research_experiment(invalid)
    except ValueError as exc:
        assert "SHA-256" in str(exc)
    else:
        raise AssertionError("Invalid fingerprint was accepted.")
    research_experiments.persist_research_experiment(report())
    assert research_experiments.list_research_experiments(symbol="XAUUSD")["count"] == 0


def test_provenance_fingerprint_participates_in_experiment_identity(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    first_report = report()
    first_report["dataset_provenance"] = {"provenance_fingerprint": "b" * 64}
    first = research_experiments.persist_research_experiment(first_report)
    changed_report = report()
    changed_report["dataset_provenance"] = {"provenance_fingerprint": "c" * 64}
    second = research_experiments.persist_research_experiment(changed_report)
    assert first["experiment_id"] != second["experiment_id"]


def test_experiment_rejects_malformed_provenance_fingerprint():
    invalid = report()
    invalid["dataset_provenance"] = {"provenance_fingerprint": "bad"}
    try:
        research_experiments._experiment_identity(invalid)
    except ValueError as exc:
        assert "provenance fingerprint" in str(exc)
    else:
        raise AssertionError("Malformed provenance fingerprint was accepted.")



def test_experiment_detail_detects_report_tampering(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    saved = research_experiments.persist_research_experiment(report())
    with database.get_connection() as connection:
        connection.execute(
            "UPDATE research_experiments SET report_json = ? WHERE experiment_id = ?",
            ('{"dataset_fingerprint":"' + "b" * 64 + '"}', saved["experiment_id"]),
        )
    try:
        research_experiments.get_research_experiment(saved["experiment_id"])
    except Exception as exc:
        assert "integrity" in str(exc).lower()
    else:
        raise AssertionError("Tampered experiment report was accepted.")

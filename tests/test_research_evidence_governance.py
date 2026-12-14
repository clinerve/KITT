from datetime import datetime, timedelta, timezone

from app.db import database
from app.intelligence.historical_replay import build_replay_manifest
from app.services import dataset_versions, research_experiments, research_evidence_governance


def setup_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "kitt.db")


def report(symbol="EURUSD", timeframe="H1"):
    return {
        "dataset_fingerprint": "a" * 64, "strategy_version": "1.0",
        "symbol": symbol, "timeframe": timeframe,
        "evaluation_engine_version": "1", "backtest_engine_version": "1",
        "parameters": {"ema": 20}, "split": {"training": [0, 60], "validation": [60, 80], "test": [80, 100]},
        "cost_assumptions": {"spread": 1},
        "partitions": {"training": {}, "validation": {}, "test": {"trade_count": 12}},
    }



def versioned_report():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = []
    price = 1.1
    for index in range(120):
        close = price + (0.00001 if index % 2 == 0 else -0.000005)
        rows.append({
            "timestamp": (start + timedelta(hours=index)).isoformat(),
            "open": price,
            "high": max(price, close) + 0.0001,
            "low": min(price, close) - 0.0001,
            "close": close,
            "volume": 100,
            "source": "fixture",
        })
        price = close
    manifest = build_replay_manifest(
        rows, "EURUSD", "H1", "fixture", warmup_candles=20
    )
    version = dataset_versions.persist_dataset_version(
        rows, "EURUSD", "H1", "fixture", manifest["provenance"]
    )
    return {
        "dataset_fingerprint": manifest["dataset_fingerprint"],
        "dataset_provenance": manifest["provenance"],
        "dataset_version": version,
        "dataset": manifest["dataset"],
        "split": manifest["split"],
        "strategy_version": "1.0",
        "symbol": "EURUSD",
        "timeframe": "H1",
        "source": "fixture",
        "evaluation_engine_version": "1",
        "backtest_engine_version": "1",
        "parameters": {"ema": 20},
        "cost_assumptions": {"spread": 1},
        "partitions": {
            "training": {"trade_count": 4},
            "validation": {"trade_count": 3},
            "test": {"trade_count": 12},
        },
    }

def test_evidence_classification_is_immutable_and_idempotent(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    experiment = research_experiments.persist_research_experiment(versioned_report())
    eid = experiment["experiment_id"]
    first = research_evidence_governance.classify_research_experiment(eid, "holdout")
    repeat = research_evidence_governance.classify_research_experiment(eid, "holdout")
    assert first["holdout_final"] is True
    assert first["holdout_read_only"] is True
    assert repeat["idempotent"] is True
    try:
        research_evidence_governance.classify_research_experiment(eid, "exploratory")
    except ValueError as exc:
        assert "immutable" in str(exc)
    else:
        raise AssertionError("Governance record was overwritten.")


def test_lineage_requires_existing_parent_and_matching_market(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    parent = research_experiments.persist_research_experiment(report())
    child = research_experiments.persist_research_experiment(report(timeframe="M15"))
    try:
        research_evidence_governance.classify_research_experiment(
            child["experiment_id"], "validation", parent["experiment_id"]
        )
    except ValueError as exc:
        assert "same symbol and timeframe" in str(exc)
    else:
        raise AssertionError("Incompatible lineage was accepted.")


def test_lineage_is_persisted_and_self_parent_rejected(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    parent = research_experiments.persist_research_experiment(report())
    child_report = report()
    child_report["parameters"] = {"ema": 21}
    child = research_experiments.persist_research_experiment(child_report)
    record = research_evidence_governance.classify_research_experiment(
        child["experiment_id"], "validation", parent["experiment_id"]
    )
    assert record["parent_experiment_id"] == parent["experiment_id"]
    assert research_evidence_governance.get_research_evidence_governance()["count"] == 1
    try:
        research_evidence_governance.classify_research_experiment(
            child["experiment_id"], "validation", child["experiment_id"]
        )
    except ValueError as exc:
        assert "own parent" in str(exc)
    else:
        raise AssertionError("Self-parent lineage was accepted.")


def test_holdout_requires_test_partition(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    data = versioned_report()
    data["partitions"] = {"training": {}, "validation": {}}
    experiment = research_experiments.persist_research_experiment(data)
    try:
        research_evidence_governance.classify_research_experiment(
            experiment["experiment_id"], "holdout"
        )
    except ValueError as exc:
        assert "test partition" in str(exc)
    else:
        raise AssertionError("Missing holdout partition was accepted.")

def test_final_holdout_rejects_legacy_unversioned_experiment(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    experiment = research_experiments.persist_research_experiment(report())
    try:
        research_evidence_governance.classify_research_experiment(
            experiment["experiment_id"], "holdout"
        )
    except ValueError as exc:
        assert "verified immutable dataset lineage" in str(exc)
    else:
        raise AssertionError("Legacy unversioned experiment was accepted as final holdout.")

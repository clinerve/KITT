from app.db import database
from app.services import research_experiments, research_experiment_comparison


def setup_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "kitt.db")


def report(fingerprint="a", fast=20, net=10.0):
    return {
        "dataset_fingerprint": fingerprint * 64,
        "strategy_version": "1.0",
        "symbol": "EURUSD",
        "timeframe": "H1",
        "evaluation_engine_version": "1",
        "backtest_engine_version": "1",
        "parameters": {"ema_fast": fast},
        "split": {"training": [0, 60], "validation": [60, 80], "test": [80, 100]},
        "cost_assumptions": {"spread": 1, "slippage": 0.1},
        "partitions": {
            "training": {"trade_count": 25, "metrics": {"net_pnl": net, "win_rate": 50.0}},
            "validation": {"trade_count": 10, "metrics": {"net_pnl": net / 2}},
            "test": {"trade_count": 5, "metrics": {"net_pnl": net / 3}},
        },
    }


def test_compatible_comparison_is_persisted_and_holdout_is_read_only(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    baseline = research_experiments.persist_research_experiment(report())
    candidate = research_experiments.persist_research_experiment(report(fast=21, net=20.0))
    original = research_experiments.get_research_experiment(baseline["experiment_id"])
    result = research_experiment_comparison.compare_research_experiments(
        baseline["experiment_id"], candidate["experiment_id"]
    )
    assert result["compatible"] is True
    assert result["partitions"]["test"]["read_only_evidence"] is True
    assert result["holdout_evidence_read_only"] is True
    assert result["strategy_optimisation_permitted_from_holdout"] is False
    assert result["partitions"]["training"]["metric_deltas_candidate_minus_baseline"]["net_pnl"] == 10.0
    assert "Low sample size" in result["partitions"]["test"]["sample_warning"]
    assert research_experiments.get_research_experiment(baseline["experiment_id"]) == original
    assert research_experiment_comparison.list_research_experiment_comparisons()["count"] == 1


def test_incompatible_dataset_is_reported_not_compared(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    a = research_experiments.persist_research_experiment(report())
    b = research_experiments.persist_research_experiment(report(fingerprint="b"))
    result = research_experiment_comparison.compare_research_experiments(
        a["experiment_id"], b["experiment_id"]
    )
    assert result["compatible"] is False
    assert "dataset_fingerprint" in result["incompatibilities"]
    assert result["partitions"] == {}


def test_comparison_is_idempotent_and_rejects_same_id(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    a = research_experiments.persist_research_experiment(report())
    b = research_experiments.persist_research_experiment(report(fast=22))
    first = research_experiment_comparison.compare_research_experiments(
        a["experiment_id"], b["experiment_id"]
    )
    second = research_experiment_comparison.compare_research_experiments(
        a["experiment_id"], b["experiment_id"]
    )
    assert first["comparison_id"] == second["comparison_id"]
    assert research_experiment_comparison.list_research_experiment_comparisons()["count"] == 1
    try:
        research_experiment_comparison.compare_research_experiments(
            a["experiment_id"], a["experiment_id"]
        )
    except ValueError as exc:
        assert "different" in str(exc)
    else:
        raise AssertionError("Same experiment was accepted.")



def test_tampered_saved_comparison_is_detected(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    a = research_experiments.persist_research_experiment(report())
    b = research_experiments.persist_research_experiment(report(fast=21))
    result = research_experiment_comparison.compare_research_experiments(
        a["experiment_id"], b["experiment_id"]
    )
    from app.db.database import get_connection
    with get_connection() as connection:
        connection.execute(
            "UPDATE research_experiment_comparisons SET result_json = ? WHERE comparison_id = ?",
            ('{"compatible":false}', result["comparison_id"]),
        )
    try:
        research_experiment_comparison.compare_research_experiments(
            a["experiment_id"], b["experiment_id"]
        )
    except Exception as exc:
        assert "integrity" in str(exc).lower()
    else:
        raise AssertionError("Tampered comparison was accepted.")

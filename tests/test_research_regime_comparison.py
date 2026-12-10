from app.db import database
from app.services import research_experiments
from app.services.research_regime_comparison import compare_regime_conditioned_experiments


def setup_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "kitt.db")


def make_report(fast, regime_net):
    groups = {
        "trending/normal": {
            "trade_count": 8,
            "wins": 5,
            "losses": 3,
            "win_rate": 62.5,
            "net_pnl": regime_net,
            "average_net_pnl": regime_net / 8,
            "profit_factor": 1.5,
            "maximum_drawdown": 3.0,
            "sample_status": "descriptive_only",
        }
    }
    partitions = {}
    for name in ("training", "validation", "test"):
        partitions[name] = {
            "trade_count": 8,
            "metrics": {"net_pnl": regime_net, "win_rate": 62.5},
            "regime_attribution": {"by_regime_and_volatility": groups},
        }
    return {
        "dataset_fingerprint": "a" * 64,
        "strategy_version": "1.0",
        "symbol": "EURUSD",
        "timeframe": "H1",
        "evaluation_engine_version": "1.1.0",
        "backtest_engine_version": "1.0.0",
        "parameters": {"ema_fast": fast},
        "split": {"training": [0, 60], "validation": [60, 80], "test": [80, 100]},
        "cost_assumptions": {"spread": 1, "slippage": 0.1},
        "partitions": partitions,
    }


def test_regime_comparison_calculates_like_for_like_group_deltas(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    baseline = research_experiments.persist_research_experiment(make_report(20, 8))
    candidate = research_experiments.persist_research_experiment(make_report(21, 16))
    result = compare_regime_conditioned_experiments(
        baseline["experiment_id"], candidate["experiment_id"]
    )
    assert result["compatible"] is True
    group = result["partitions"]["validation"]["groups"]["trending/normal"]
    assert group["metric_deltas_candidate_minus_baseline"]["net_pnl"] == 8
    assert group["sample_warning"] is None
    assert result["partitions"]["test"]["read_only_evidence"] is True
    assert result["strategy_optimisation_permitted_from_holdout"] is False


def test_regime_comparison_marks_small_samples_and_missing_groups(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    a_report = make_report(20, 8)
    b_report = make_report(21, 12)
    for report in (a_report, b_report):
        report["partitions"]["training"]["regime_attribution"]["by_regime_and_volatility"]["trending/normal"]["trade_count"] = 3
    b_report["partitions"]["validation"]["regime_attribution"]["by_regime_and_volatility"] = {}
    a = research_experiments.persist_research_experiment(a_report)
    b = research_experiments.persist_research_experiment(b_report)
    result = compare_regime_conditioned_experiments(a["experiment_id"], b["experiment_id"])
    assert "fewer than five" in result["partitions"]["training"]["groups"]["trending/normal"]["sample_warning"]
    assert result["partitions"]["validation"]["status"] == "missing_regime_evidence"


def test_regime_comparison_rejects_incompatible_datasets(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    a_report = make_report(20, 8)
    b_report = make_report(21, 12)
    b_report["dataset_fingerprint"] = "b" * 64
    a = research_experiments.persist_research_experiment(a_report)
    b = research_experiments.persist_research_experiment(b_report)
    result = compare_regime_conditioned_experiments(a["experiment_id"], b["experiment_id"])
    assert result["compatible"] is False
    assert "dataset_fingerprint" in result["incompatibilities"]
    assert result["partitions"] == {}

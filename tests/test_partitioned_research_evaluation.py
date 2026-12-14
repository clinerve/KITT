from datetime import datetime, timedelta, timezone

import pytest

from app.intelligence.backtest import run_historical_backtest
from app.services.historical_replay import evaluate_historical_partitions


def make_candles(count=900):
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    rows = []
    price = 1.1
    for index in range(count):
        drift = 0.00003 if (index // 90) % 2 == 0 else -0.000025
        opening = price
        close = price + drift
        rows.append({
            "timestamp": (start + timedelta(minutes=index)).isoformat(),
            "open": opening,
            "high": max(opening, close) + 0.00008,
            "low": min(opening, close) - 0.00008,
            "close": close,
            "volume": 100,
            "source": "fixture",
        })
        price = close
    return rows


def test_backtest_scoring_starts_at_requested_partition_boundary():
    rows = make_candles()
    full = run_historical_backtest(
        rows[:700], "EURUSD", "M1", "fixture",
        evaluation_start_index=500,
    )
    assert all(
        rows.index(next(row for row in rows if row["timestamp"] == trade["signal_timestamp"])) >= 500
        for trade in full["trades"]
    )
    assert full["dataset"]["evaluation_start_index"] == 500


def test_backtest_rejects_invalid_evaluation_boundary():
    rows = make_candles()
    with pytest.raises(ValueError, match="evaluation_start_index"):
        run_historical_backtest(
            rows, "EURUSD", "M1", "fixture",
            evaluation_start_index=True,
        )


def test_partition_evaluator_returns_fingerprint_and_isolation_controls(monkeypatch):
    rows = make_candles()
    monkeypatch.setattr(
        "app.services.historical_replay._load",
        lambda *args: ("EURUSD", "M1", "fixture", rows),
    )
    report = evaluate_historical_partitions(
        "EURUSD", "M1", "fixture", limit=900
    )
    assert len(report["dataset_fingerprint"]) == 64
    assert report["dataset_version"]["dataset_fingerprint"] == report["dataset_fingerprint"]
    assert report["dataset_version"]["immutable"] is True
    assert report["dataset_version"]["dataset_version_id"]
    assert report["lineage_verification"]["status"] == "verified"
    assert report["lineage_verification"]["dataset_version_id"] == report["dataset_version"]["dataset_version_id"]
    assert report["controls"]["dataset_lineage_verified"] is True
    assert report["controls"]["signals_scored_only_inside_own_partition"] is True
    assert report["controls"]["positions_closed_within_own_partition"] is True
    assert report["controls"]["test_partition_used_for_parameter_tuning"] is False
    assert report["dataset_quality"]["status"] == "healthy"
    assert report["dataset_quality"]["quality_score"] == 100
    assert set(report["partitions"]) == {"training", "validation", "test"}
    for part in report["partitions"].values():
        if part["status"] == "completed":
            assert part["evidence_quality"]["status"] == "assessed"
            assert part["evidence_quality"]["dimensions"]["partition_isolation"] == "verified"
            assert part["evidence_quality"]["controls"]["execution_enabled"] is False
        for trade in part.get("trades", []):
            assert trade["exit_reason"] in {"stop_loss", "take_profit", "end_of_dataset"}


def test_partition_evaluation_does_not_score_warmup_signals(monkeypatch):
    rows = make_candles()
    monkeypatch.setattr(
        "app.services.historical_replay._load",
        lambda *args: ("EURUSD", "M1", "fixture", rows),
    )
    report = evaluate_historical_partitions(
        "EURUSD", "M1", "fixture", limit=900
    )
    for name, part in report["partitions"].items():
        if part["status"] != "completed":
            continue
        start = report["split"]["partitions"][name]["start_index"]
        for trade in part["trades"]:
            signal_index = next(
                i for i, row in enumerate(rows)
                if row["timestamp"] == trade["signal_timestamp"]
            )
            exit_index = next(
                i for i, row in enumerate(rows)
                if row["timestamp"] == trade["exit_timestamp"]
            )
            end = report["split"]["partitions"][name]["end_index_exclusive"]
            assert signal_index >= start
            assert exit_index < end



def test_partition_evaluation_includes_cost_stress_scenarios(monkeypatch):
    rows = make_candles()
    monkeypatch.setattr(
        "app.services.historical_replay._load",
        lambda *args: ("EURUSD", "M1", "fixture", rows),
    )
    report = evaluate_historical_partitions(
        "EURUSD", "M1", "fixture", limit=900
    )

    assert report["evaluation_engine_version"] == "2.4.0"
    assert report["controls"]["stress_scenarios_reuse_identical_signals"] is True
    assert report["cost_assumptions"]["stress_method"]["cost_multipliers"] == [
        1.0, 1.25, 1.5, 2.0
    ]

    completed = [
        part for part in report["partitions"].values()
        if part["status"] == "completed"
    ]
    assert completed
    for part in completed:
        assessment = part["robustness_assessment"]
        assert assessment["status"] == "completed"
        assert assessment["signals_held_constant"] is True
        assert [item["cost_multiplier"] for item in assessment["scenarios"]] == [
            1.0, 1.25, 1.5, 2.0
        ]
        assert assessment["scenarios"][0]["net_pnl"] == part["metrics"]["net_pnl"]
        assert assessment["scenarios"][0]["net_pnl_delta_vs_baseline"] == 0
        assert all(
            item["total_costs"] >= 0 for item in assessment["scenarios"]
        )



def test_partition_evaluation_includes_regime_robustness_assessment(monkeypatch):
    rows = make_candles()
    monkeypatch.setattr(
        "app.services.historical_replay._load",
        lambda *args: ("EURUSD", "M1", "fixture", rows),
    )
    report = evaluate_historical_partitions(
        "EURUSD", "M1", "fixture", limit=900
    )
    assert report["evaluation_engine_version"] == "2.4.0"
    completed = [
        part for part in report["partitions"].values()
        if part["status"] == "completed"
    ]
    assert completed
    for part in completed:
        assessment = part["regime_robustness"]
        assert assessment["classified_trades"] == part["regime_attribution"]["classified_trades"]
        assert assessment["controls"]["parameter_optimization_performed"] is False
        assert assessment["controls"]["holdout_used_for_optimization"] is False
        assert assessment["positive_groups"] + assessment["negative_groups"] + assessment["flat_groups"] == assessment["eligible_group_count"]
        assert assessment["observed_group_count"] == len(part["regime_attribution"]["by_regime_and_volatility"])

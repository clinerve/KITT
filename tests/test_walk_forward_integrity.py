import math
import pytest

from app.intelligence.walk_forward import evaluate_walk_forward


def records(count=20):
    return [
        {"trade_id": str(index), "created_at": f"2026-01-{index + 1:02d}T00:00:00+00:00",
         "net_pnl": 2.0 if index % 2 == 0 else -1.0}
        for index in range(count)
    ]


def test_walk_forward_orders_records_chronologically():
    source = records()
    shuffled = list(reversed(source))
    result = evaluate_walk_forward(shuffled, minimum_observations=4)
    assert result["observations"] == 20
    assert result["development"]["observations"] == 14
    assert result["validation"]["observations"] == 6


@pytest.mark.parametrize("value", [None, "bad", float("nan"), float("inf"), -float("inf")])
def test_walk_forward_rejects_non_finite_or_non_numeric_results(value):
    data = records()
    data[0]["net_pnl"] = value
    with pytest.raises(ValueError, match="numeric and finite"):
        evaluate_walk_forward(data, minimum_observations=4)


def test_walk_forward_rejects_missing_timestamps_and_duplicate_ids():
    data = records()
    data[0]["created_at"] = ""
    with pytest.raises(ValueError, match="timestamp"):
        evaluate_walk_forward(data, minimum_observations=4)
    data = records()
    data[1]["trade_id"] = data[0]["trade_id"]
    with pytest.raises(ValueError, match="duplicate trade IDs"):
        evaluate_walk_forward(data, minimum_observations=4)


@pytest.mark.parametrize("ratio", [float("nan"), float("inf"), True, "0.7"])
def test_walk_forward_rejects_invalid_development_ratio(ratio):
    with pytest.raises(ValueError, match="development_ratio"):
        evaluate_walk_forward(records(), development_ratio=ratio, minimum_observations=4)


def test_walk_forward_rejects_invalid_minimum_observations():
    with pytest.raises(ValueError, match="integer"):
        evaluate_walk_forward(records(), minimum_observations=True)

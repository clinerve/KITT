import pytest

from app.intelligence.walk_forward import evaluate_walk_forward


def make_records(values):
    return [
        {
            "trade_id": str(index),
            "created_at": f"2026-01-{index + 1:02d}T00:00:00+00:00",
            "net_pnl": value,
        }
        for index, value in enumerate(values)
    ]


def test_walk_forward_creates_chronological_non_overlapping_windows():
    result = evaluate_walk_forward(
        make_records([2.0] * 20),
        minimum_observations=20,
        development_ratio=0.70,
        window_count=3,
    )
    assert result["status"] == "historical_validation_passed"
    assert result["development"]["observations"] == 14
    assert result["validation"]["observations"] == 6
    assert result["windows_passed"] == 3
    assert [item["validation"]["observations"] for item in result["windows"]] == [2, 2, 2]
    assert result["windows"][0]["validation_end_index_exclusive"] == result["windows"][1]["validation_start_index"]
    assert result["controls"]["validation_windows_non_overlapping"] is True


def test_walk_forward_fails_when_any_later_window_is_negative():
    values = [2.0] * 14 + [2.0, 2.0, 2.0, 2.0, -5.0, -5.0]
    result = evaluate_walk_forward(make_records(values), minimum_observations=20, window_count=3)
    assert result["status"] == "out_of_sample_inconsistent"
    assert result["windows_passed"] < 3
    assert result["validation_passed"] is False


def test_walk_forward_marks_too_small_windows_insufficient():
    result = evaluate_walk_forward(
        make_records([1.0] * 20),
        development_ratio=0.80,
        minimum_observations=20,
        window_count=4,
    )
    assert result["status"] == "insufficient_window_data"
    assert result["windows"] == []
    assert result["validation_passed"] is False


@pytest.mark.parametrize("window_count", [True, 1, 11, 1.5])
def test_walk_forward_rejects_invalid_window_count(window_count):
    with pytest.raises(ValueError, match="window_count"):
        evaluate_walk_forward(make_records([1.0] * 20), window_count=window_count)

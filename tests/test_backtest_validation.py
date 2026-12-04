
from app.intelligence.backtest_validation import (
    evaluate_backtest_robustness,
)


def make_trades(count=50, gross=2.0, costs=0.2):
    trades = []

    for index in range(count):
        trades.append({
            "trade_id": f"trade-{index}",
            "entry_timestamp": (
                f"2026-01-{(index // 24) + 1:02d}"
                f"T{index % 24:02d}:00:00"
            ),
            "gross_pnl": gross,
            "costs": costs,
            "net_pnl": gross - costs,
        })

    return trades


def test_robustness_validation_with_positive_results():
    result = evaluate_backtest_robustness(
        make_trades(),
        minimum_validation_trades=10,
    )

    assert result["status"] == (
        "holds_under_validation_and_moderate_cost_stress"
    )

    assert result["development"]["observations"] == 35
    assert result["out_of_sample"]["observations"] == 15
    assert result["automatic_promotion"] is False


def test_robustness_validation_detects_cost_sensitivity():
    result = evaluate_backtest_robustness(
        make_trades(gross=0.2, costs=0.3),
        minimum_validation_trades=10,
    )

    assert result["status"] == (
        "sensitive_to_validation_or_cost_stress"
    )


def test_robustness_validation_flags_small_samples():
    result = evaluate_backtest_robustness(
        make_trades(count=15),
        minimum_validation_trades=10,
    )

    assert result["status"] == "insufficient_sample"


def test_invalid_development_fraction_is_rejected():
    try:
        evaluate_backtest_robustness(
            make_trades(),
            development_fraction=0.95,
        )
    except ValueError:
        return

    raise AssertionError("Invalid development fraction was accepted.")

import pytest

from app.execution.performance import calculate_performance


def test_empty_performance():
    result = calculate_performance([])

    assert result["trade_count"] == 0
    assert result["net_pnl"] == 0
    assert result["profit_factor"] is None


def test_performance_metrics():
    trades = [
        {"net_pnl": 10.0, "gross_pnl": 12.0, "costs": 2.0},
        {"net_pnl": -5.0, "gross_pnl": -3.0, "costs": 2.0},
        {"net_pnl": -2.0, "gross_pnl": 0.0, "costs": 2.0},
        {"net_pnl": 8.0, "gross_pnl": 10.0, "costs": 2.0},
    ]

    result = calculate_performance(trades)

    assert result["trade_count"] == 4
    assert result["winning_trades"] == 2
    assert result["losing_trades"] == 2
    assert result["win_rate"] == 50.0
    assert result["gross_pnl"] == 19.0
    assert result["total_costs"] == 8.0
    assert result["net_pnl"] == 11.0
    assert result["maximum_consecutive_losses"] == 2
    assert result["profit_factor"] == pytest.approx(18 / 7)


def test_non_finite_performance_is_rejected():
    trades = [
        {"net_pnl": float("nan"), "gross_pnl": 1, "costs": 0}
    ]

    with pytest.raises(ValueError):
        calculate_performance(trades)


def test_invalid_trade_collection_is_rejected():
    with pytest.raises(ValueError):
        calculate_performance({})

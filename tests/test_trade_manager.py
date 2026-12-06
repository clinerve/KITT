
import pytest

from app.execution.trade_manager import (
    determine_exit_reason,
    close_position,
)


def position(side="long"):
    if side == "short":
        return {
            "id": 1,
            "symbol": "EURUSD",
            "timeframe": "H1",
            "side": "short",
            "quantity": 2.0,
            "entry_price": 1.1000,
            "stop_loss": 1.1050,
            "take_profit": 1.0900,
            "status": "open",
            "opened_at": "2026-01-01T00:00:00+00:00",
        }

    return {
        "id": 1,
        "symbol": "EURUSD",
        "timeframe": "H1",
        "side": "long",
        "quantity": 2.0,
        "entry_price": 1.1000,
        "stop_loss": 1.0950,
        "take_profit": 1.1100,
        "status": "open",
        "opened_at": "2026-01-01T00:00:00+00:00",
    }


def test_long_stop_loss():
    result = determine_exit_reason(
        position(),
        {"high": 1.1010, "low": 1.0940},
    )

    assert result == "stop_loss"


def test_long_take_profit():
    result = determine_exit_reason(
        position(),
        {"high": 1.1110, "low": 1.0990},
    )

    assert result == "take_profit"


def test_stop_precedes_target_when_both_hit():
    result = determine_exit_reason(
        position(),
        {"high": 1.1120, "low": 1.0940},
    )

    assert result == "stop_loss"


def test_short_stop_loss():
    result = determine_exit_reason(
        position("short"),
        {"high": 1.1060, "low": 1.0990},
    )

    assert result == "stop_loss"


def test_short_take_profit():
    result = determine_exit_reason(
        position("short"),
        {"high": 1.1010, "low": 1.0890},
    )

    assert result == "take_profit"


def test_close_position_calculates_pnl():
    result = close_position(
        position(),
        exit_price=1.1050,
        exit_reason="take_profit",
        exit_timestamp="2026-01-01T02:00:00+00:00",
        costs=0.002,
    )

    assert result["trade"]["gross_pnl"] == pytest.approx(0.01)
    assert result["trade"]["net_pnl"] == pytest.approx(0.008)
    assert result["position"]["status"] == "closed"


def test_closed_position_cannot_be_closed_again():
    item = position()
    item["status"] = "closed"

    with pytest.raises(ValueError):
        close_position(item, 1.1050, "take_profit")


import pytest

from app.execution.position_manager import (
    create_position,
    calculate_unrealized_pnl,
    update_position,
)


def sample_order(side="long"):
    return {
        "symbol": "EURUSD",
        "timeframe": "H1",
        "side": side,
        "quantity": 2.0,
        "stop_loss": 1.0950,
        "take_profit": 1.1100,
    }


def sample_fill():
    return {
        "quantity": 2.0,
        "fill_price": 1.1000,
    }


def test_create_position():
    result = create_position(
        order_id=1,
        order=sample_order(),
        fill=sample_fill(),
    )

    assert result["status"] == "open"
    assert result["quantity"] == 2.0
    assert result["entry_price"] == 1.1000


def test_invalid_order_id_is_rejected():
    with pytest.raises(ValueError):
        create_position(0, sample_order(), sample_fill())


def test_long_unrealized_pnl():
    position = create_position(
        1, sample_order("long"), sample_fill()
    )

    result = calculate_unrealized_pnl(position, 1.1050)

    assert result == pytest.approx(0.01)


def test_short_unrealized_pnl():
    position = create_position(
        1, sample_order("short"), sample_fill()
    )

    result = calculate_unrealized_pnl(position, 1.0950)

    assert result == pytest.approx(0.01)


def test_update_position():
    position = create_position(
        1, sample_order(), sample_fill()
    )

    updated = update_position(
        position,
        {
            "timestamp": "2026-01-01T01:00:00+00:00",
            "close": 1.1050,
        },
    )

    assert updated["last_price"] == 1.1050
    assert updated["unrealized_pnl"] == pytest.approx(0.01)


def test_closed_position_cannot_be_updated():
    position = create_position(
        1, sample_order(), sample_fill()
    )
    position["status"] = "closed"

    with pytest.raises(ValueError):
        update_position(position, {"timestamp": "x", "close": 1.1})

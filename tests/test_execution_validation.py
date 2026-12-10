import pytest

from app.execution.validation import validate_order


def valid_order():
    return {
        "symbol": "EURUSD",
        "timeframe": "H1",
        "side": "long",
        "quantity": 1.0,
        "order_type": "market",
        "source": "historical_test",
        "stop_loss": 1.1000,
        "take_profit": 1.1200,
    }


def test_valid_order_is_accepted():
    result = validate_order(valid_order())

    assert result["valid"] is True
    assert result["errors"] == []
    assert result["order"]["symbol"] == "EURUSD"


def test_symbol_is_normalized():
    order = valid_order()
    order["symbol"] = " eurusd "

    result = validate_order(order)

    assert result["valid"] is True
    assert result["order"]["symbol"] == "EURUSD"


def test_timeframe_is_normalized():
    order = valid_order()
    order["timeframe"] = "h1"

    result = validate_order(order)

    assert result["valid"] is True
    assert result["order"]["timeframe"] == "H1"


def test_unsupported_symbol_is_rejected():
    order = valid_order()
    order["symbol"] = "GBPUSD"

    result = validate_order(order)

    assert result["valid"] is False
    assert "Unsupported symbol." in result["errors"]


def test_unsupported_timeframe_is_rejected():
    order = valid_order()
    order["timeframe"] = "M2"

    result = validate_order(order)

    assert result["valid"] is False


def test_invalid_side_is_rejected():
    order = valid_order()
    order["side"] = "buy"

    result = validate_order(order)

    assert result["valid"] is False


def test_unsupported_order_type_is_rejected():
    order = valid_order()
    order["order_type"] = "limit"

    result = validate_order(order)

    assert result["valid"] is False


@pytest.mark.parametrize(
    "quantity",
    [
        0,
        -1,
        None,
        True,
        float("inf"),
        float("nan"),
        "1.0",
    ],
)
def test_invalid_quantity_is_rejected(quantity):
    order = valid_order()
    order["quantity"] = quantity

    result = validate_order(order)

    assert result["valid"] is False


def test_invalid_stop_loss_is_rejected():
    order = valid_order()
    order["stop_loss"] = -1

    result = validate_order(order)

    assert result["valid"] is False


def test_invalid_take_profit_is_rejected():
    order = valid_order()
    order["take_profit"] = float("nan")

    result = validate_order(order)

    assert result["valid"] is False


def test_optional_stop_loss_and_take_profit():
    order = valid_order()
    order["stop_loss"] = None
    order["take_profit"] = None

    result = validate_order(order)

    assert result["valid"] is True
    assert result["order"]["stop_loss"] is None
    assert result["order"]["take_profit"] is None


def test_invalid_source_is_rejected():
    order = valid_order()
    order["source"] = ""

    result = validate_order(order)

    assert result["valid"] is False


def test_non_dictionary_order_is_rejected():
    result = validate_order(None)

    assert result["valid"] is False


def test_missing_quantity_is_rejected():
    order = valid_order()
    del order["quantity"]

    result = validate_order(order)

    assert result["valid"] is False


def test_short_order_is_accepted():
    order = valid_order()
    order["side"] = "short"

    result = validate_order(order)

    assert result["valid"] is True
    assert result["order"]["side"] == "short"

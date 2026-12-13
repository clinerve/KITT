import pytest

from app.services.long_trading_risk import position_stop_risk_cash


@pytest.mark.parametrize(
    "position,instrument,expected",
    [
        ({"direction": "BUY", "price_open": 1.1000, "stop_loss": 1.0990, "volume": 0.20},
         {"trade_tick_size": 0.00001, "trade_tick_value_loss": 1.0}, 20.0),
        ({"direction": "SELL", "price_open": 1.1000, "stop_loss": 1.1010, "volume": 0.20},
         {"trade_tick_size": 0.00001, "trade_tick_value_loss": 1.0}, 20.0),
        # A stop above a BUY entry or below a SELL entry locks in price profit;
        # it must not be counted as fresh adverse stop exposure.
        ({"direction": "BUY", "price_open": 1.1000, "stop_loss": 1.1010, "volume": 0.20},
         {"trade_tick_size": 0.00001, "trade_tick_value_loss": 1.0}, 0.0),
        ({"direction": "SELL", "price_open": 1.1000, "stop_loss": 1.0990, "volume": 0.20},
         {"trade_tick_size": 0.00001, "trade_tick_value_loss": 1.0}, 0.0),
    ],
)
def test_position_stop_risk_cash_counts_only_adverse_exposure(position, instrument, expected):
    assert position_stop_risk_cash(position, instrument) == pytest.approx(expected)


def test_position_stop_risk_cash_accepts_mt5_numeric_position_types():
    instrument = {"trade_tick_size": 0.00001, "trade_tick_value": 1.0}
    buy = {"type": "0", "price_open": 1.1000, "stop_loss": 1.0990, "volume": 0.10}
    sell = {"type": "1", "price_open": 1.1000, "stop_loss": 1.1010, "volume": 0.10}
    assert position_stop_risk_cash(buy, instrument) == pytest.approx(10.0)
    assert position_stop_risk_cash(sell, instrument) == pytest.approx(10.0)


@pytest.mark.parametrize(
    "position,instrument",
    [
        ({"direction": "BUY", "price_open": 1.1, "stop_loss": 0, "volume": 0.1},
         {"trade_tick_size": 0.00001, "trade_tick_value": 1}),
        ({"direction": "HOLD", "price_open": 1.1, "stop_loss": 1.09, "volume": 0.1},
         {"trade_tick_size": 0.00001, "trade_tick_value": 1}),
        ({"direction": "BUY", "price_open": 1.1, "stop_loss": 1.09, "volume": 0.1},
         {"trade_tick_size": 0, "trade_tick_value": 1}),
    ],
)
def test_position_stop_risk_cash_fails_closed_on_missing_or_invalid_broker_facts(position, instrument):
    with pytest.raises(ValueError):
        position_stop_risk_cash(position, instrument)

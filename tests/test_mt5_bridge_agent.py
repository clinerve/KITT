import importlib.util
import sys
import types
from pathlib import Path


BRIDGE_PATH = (
    Path(__file__).resolve().parents[1]
    / "bridge_agent"
    / "mt5_bridge.py"
)


def _load_bridge(monkeypatch, margin_calculator=None):
    fake_mt5 = types.SimpleNamespace(
        ORDER_TYPE_BUY=0,
        ORDER_TYPE_SELL=1,
        TIMEFRAME_M1=1,
        TIMEFRAME_M5=5,
        TIMEFRAME_M15=15,
        TIMEFRAME_M30=30,
        TIMEFRAME_H1=60,
        TIMEFRAME_H4=240,
        TIMEFRAME_D1=1440,
        TIMEFRAME_W1=10080,
        order_calc_margin=margin_calculator or (lambda action, symbol, volume, price: volume * 230),
    )
    fake_time_utils = types.SimpleNamespace(
        normalize_mt5_epoch=lambda value, offset=0.0, milliseconds=False: value
    )
    monkeypatch.setitem(sys.modules, "MetaTrader5", fake_mt5)
    monkeypatch.setitem(sys.modules, "time_utils", fake_time_utils)
    spec = importlib.util.spec_from_file_location("kitt_test_mt5_bridge", BRIDGE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, fake_mt5


def test_python_bridge_calculates_directional_margin_per_lot(monkeypatch):
    def calc(action, symbol, volume, price):
        return volume * (230 if action == 0 else 231)

    bridge, mt5 = _load_bridge(monkeypatch, calc)
    mt5.symbol_select = lambda symbol, visible: True
    mt5.symbol_info = lambda symbol: types.SimpleNamespace(
        point=0.01,
        trade_tick_size=0.01,
        trade_tick_value=1.0,
        trade_tick_value_profit=1.1,
        trade_tick_value_loss=1.0,
        trade_contract_size=100.0,
        currency_profit="USD",
        currency_margin="USD",
        volume_min=0.01,
        volume_max=100.0,
        volume_step=0.01,
        digits=2,
        trade_mode=4,
        visible=True,
    )
    mt5.symbol_info_tick = lambda symbol: types.SimpleNamespace(
        bid=2300.0, ask=2300.2, time_msc=1765380000000
    )

    snapshot = bridge._instrument_snapshot("XAUUSD", "XAUUSD")

    assert snapshot["trade_tick_value_loss"] == 1.0
    assert snapshot["contract_size"] == 100.0
    assert snapshot["margin_per_lot_buy"] == 230.0
    assert snapshot["margin_per_lot_sell"] == 231.0
    assert snapshot["currency_profit"] == "USD"
    assert snapshot["currency_margin"] == "USD"


def test_python_bridge_margin_calculation_fails_closed(monkeypatch):
    def unavailable(*args):
        raise RuntimeError("MT5 margin calculator unavailable")

    bridge, _ = _load_bridge(monkeypatch, unavailable)
    assert bridge._margin_per_lot(0, "XAUUSD", 1.0, 2300.0) is None



def test_python_bridge_reports_account_margin_and_leverage(monkeypatch):
    bridge, mt5 = _load_bridge(monkeypatch)
    mt5.terminal_info = lambda: types.SimpleNamespace(connected=True)
    mt5.account_info = lambda: types.SimpleNamespace(
        login=123456,
        server="Headway-Demo",
        trade_allowed=True,
        trade_expert=True,
        currency="USD",
        balance=15000.0,
        equity=15010.0,
        margin=250.0,
        margin_free=14760.0,
        leverage=1000,
    )
    mt5.symbol_select = lambda symbol, visible: True
    mt5.symbol_info = lambda symbol: types.SimpleNamespace(
        point=0.01,
        trade_tick_size=0.01,
        trade_tick_value=1.0,
        trade_tick_value_profit=1.1,
        trade_tick_value_loss=1.0,
        trade_contract_size=100.0,
        currency_profit="USD",
        currency_margin="USD",
        volume_min=0.01,
        volume_max=100.0,
        volume_step=0.01,
        digits=2,
        trade_mode=4,
        visible=True,
    )
    mt5.symbol_info_tick = lambda symbol: types.SimpleNamespace(
        bid=2300.0, ask=2300.2, time_msc=1765380000000
    )

    payload = bridge._account_payload("HEADWAY", "123456", "Headway-Demo")

    assert payload["used_margin"] == 250.0
    assert payload["free_margin"] == 14760.0
    assert payload["leverage"] == 1000
    assert payload["authenticated"] is True
    assert len(payload["instruments"]) == 2

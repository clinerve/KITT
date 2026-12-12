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
        ACCOUNT_TRADE_MODE_DEMO=0,
        ACCOUNT_TRADE_MODE_CONTEST=1,
        ACCOUNT_TRADE_MODE_REAL=2,
        ORDER_TYPE_BUY=0,
        ORDER_TYPE_SELL=1,
        POSITION_TYPE_BUY=0,
        POSITION_TYPE_SELL=1,
        DEAL_TYPE_BUY=0,
        DEAL_TYPE_SELL=1,
        DEAL_ENTRY_IN=0,
        DEAL_ENTRY_OUT=1,
        DEAL_ENTRY_INOUT=2,
        DEAL_ENTRY_OUT_BY=3,
        positions_get=lambda: (),
        history_deals_get=lambda start, end: (),
        last_error=lambda: (1, "success"),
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
        trade_mode=mt5.ACCOUNT_TRADE_MODE_DEMO,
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
    assert payload["account_trade_mode"] == "DEMO"
    assert payload["authenticated"] is True
    assert len(payload["instruments"]) == 2



def test_python_bridge_includes_owned_and_manual_positions_without_trading(monkeypatch):
    bridge, mt5 = _load_bridge(monkeypatch)
    mt5.positions_get = lambda: (
        types.SimpleNamespace(
            ticket=101, identifier=9001, symbol="XAUUSD", type=mt5.POSITION_TYPE_BUY,
            time_msc=1765380000000, volume=0.02, price_open=2300.0,
            price_current=2301.0, profit=2.0, swap=-0.1, sl=2290.0, tp=2320.0,
            magic=12345, comment="KQABCDEF0123",
        ),
        types.SimpleNamespace(
            ticket=102, identifier=9002, symbol="EURUSD", type=mt5.POSITION_TYPE_SELL,
            time_msc=1765380001000, volume=0.01, price_open=1.1,
            price_current=1.099, profit=1.0, swap=0.0, sl=0.0, tp=0.0,
            magic=0, comment="manual",
        ),
        types.SimpleNamespace(
            ticket=103, identifier=9003, symbol="GBPUSD", type=mt5.POSITION_TYPE_BUY,
            time_msc=1765380002000, volume=0.1, price_open=1.2,
            price_current=1.2, profit=0.0, swap=0.0, sl=0.0, tp=0.0,
            magic=0, comment="unsupported",
        ),
    )
    result = bridge._position_snapshots()
    assert len(result) == 2
    assert result[0]["ticket"] == "101"
    assert result[0]["position_id"] == "9001"
    assert result[0]["magic"] == 12345
    assert result[0]["comment"] == "KQABCDEF0123"
    assert result[1]["ticket"] == "102"
    assert result[1]["symbol"] == "EURUSD"


def test_python_bridge_includes_supported_deal_history_and_marks_truncation(monkeypatch):
    bridge, mt5 = _load_bridge(monkeypatch)
    def deal(ticket, symbol="XAUUSD", *, magic=12345, comment="KQABCDEF0123"):
        return types.SimpleNamespace(
            ticket=ticket, position_id=9001, symbol=symbol,
            type=mt5.DEAL_TYPE_BUY, entry=mt5.DEAL_ENTRY_IN,
            time_msc=1765380000000 + ticket, volume=0.02, price=2300.0,
            profit=0.0, commission=-0.5, swap=0.0, fee=0.0,
            magic=magic, comment=comment,
        )
    mt5.history_deals_get = lambda start, end: (
        deal(1), deal(2, symbol="GBPUSD"), deal(3, magic=0, comment="manual")
    )
    result, truncated = bridge._deal_history_snapshot()
    assert truncated is False
    assert [item["ticket"] for item in result] == ["1", "3"]
    assert result[0]["commission"] == -0.5
    assert result[0]["entry"] == "IN"

    mt5.history_deals_get = lambda start, end: tuple(
        deal(ticket) for ticket in range(501)
    )
    result, truncated = bridge._deal_history_snapshot()
    assert truncated is True
    assert len(result) == 500


def test_python_bridge_fails_closed_when_mt5_positions_or_history_unavailable(monkeypatch):
    bridge, mt5 = _load_bridge(monkeypatch)
    mt5.positions_get = lambda: None
    try:
        bridge._position_snapshots()
        assert False, "Unavailable positions must not be treated as a flat account."
    except RuntimeError as error:
        assert "open-position snapshot unavailable" in str(error)

    mt5.history_deals_get = lambda start, end: None
    try:
        bridge._deal_history_snapshot()
        assert False, "Unavailable deal history must not be treated as complete."
    except RuntimeError as error:
        assert "deal history unavailable" in str(error)


def test_python_bridge_account_payload_contains_position_and_deal_telemetry(monkeypatch):
    bridge, mt5 = _load_bridge(monkeypatch)
    mt5.terminal_info = lambda: types.SimpleNamespace(connected=True)
    mt5.account_info = lambda: types.SimpleNamespace(
        login=123456, server="Headway-Demo", trade_allowed=True, trade_expert=True,
        currency="USD", balance=15000.0, equity=15010.0, margin=250.0,
        margin_free=14760.0, leverage=1000,
    )
    mt5.symbol_select = lambda symbol, visible: True
    mt5.symbol_info = lambda symbol: types.SimpleNamespace(
        point=0.01, trade_tick_size=0.01, trade_tick_value=1.0,
        trade_tick_value_profit=1.1, trade_tick_value_loss=1.0,
        trade_contract_size=100.0, currency_profit="USD", currency_margin="USD",
        volume_min=0.01, volume_max=100.0, volume_step=0.01,
        digits=2, trade_mode=4, visible=True,
    )
    mt5.symbol_info_tick = lambda symbol: types.SimpleNamespace(
        bid=2300.0, ask=2300.2, time_msc=1765380000000
    )
    mt5.positions_get = lambda: ()
    mt5.history_deals_get = lambda start, end: ()

    payload = bridge._account_payload("HEADWAY", "123456", "Headway-Demo")
    assert payload["positions"] == []
    assert payload["deals"] == []
    assert payload["deal_history_truncated"] is False


def test_python_bridge_unknown_account_trade_mode_fails_closed(monkeypatch):
    bridge, mt5 = _load_bridge(monkeypatch)
    mt5.terminal_info = lambda: types.SimpleNamespace(connected=True)
    mt5.account_info = lambda: types.SimpleNamespace(
        login=123456, server="Headway-Demo", trade_allowed=True, trade_expert=True,
        currency="USD", balance=15000.0, equity=15010.0, margin=250.0,
        margin_free=14760.0, leverage=1000, trade_mode=99,
    )
    mt5.positions_get = lambda: ()
    mt5.history_deals_get = lambda start, end: ()
    mt5.symbol_select = lambda symbol, visible: False

    payload = bridge._account_payload("HEADWAY", "123456", "Headway-Demo")

    assert payload["account_trade_mode"] == "UNKNOWN"


def test_python_bridge_missing_account_trade_mode_fails_closed(monkeypatch):
    bridge, mt5 = _load_bridge(monkeypatch)
    mt5.terminal_info = lambda: types.SimpleNamespace(connected=True)
    mt5.account_info = lambda: types.SimpleNamespace(
        login=123456, server="Headway-Demo", trade_allowed=True, trade_expert=True,
        currency="USD", balance=15000.0, equity=15010.0, margin=250.0,
        margin_free=14760.0, leverage=1000,
    )
    mt5.positions_get = lambda: ()
    mt5.history_deals_get = lambda start, end: ()
    mt5.symbol_select = lambda symbol, visible: False

    payload = bridge._account_payload("HEADWAY", "123456", "Headway-Demo")

    assert payload["account_trade_mode"] == "UNKNOWN"


def test_python_bridge_rejects_non_integer_account_trade_mode(monkeypatch):
    bridge, mt5 = _load_bridge(monkeypatch)
    assert bridge._account_trade_mode(types.SimpleNamespace(trade_mode=0.5)) == "UNKNOWN"
    assert bridge._account_trade_mode(types.SimpleNamespace(trade_mode="0")) == "UNKNOWN"

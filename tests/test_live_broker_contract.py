import math
import pytest

from app.live.broker import (
    BrokerHealth,
    BrokerOrderRequest,
    LiveIntegrationUnavailable,
    get_live_integration_status,
    require_live_adapter,
    validate_live_order_request,
    validate_live_order_against_market,
)


def test_live_status_is_truthfully_fail_closed():
    status = get_live_integration_status()
    assert status["status"] == "ENABLED_NOT_CONNECTED"
    assert status["live_capability_enabled"] is True
    assert status["environment_selectable"] is True
    assert status["execution_ready"] is False
    assert status["adapter_configured"] is False
    assert status["authenticated"] is False
    assert status["trading_enabled"] is False
    assert status["order_submission_enabled"] is False
    assert status["supported_instruments"] == ["EURUSD", "XAUUSD"]


def test_live_adapter_is_required():
    with pytest.raises(LiveIntegrationUnavailable, match="not configured"):
        require_live_adapter(None)


class UnhealthyAdapter:
    def health(self):
        return BrokerHealth(
            connected=True,
            authenticated=False,
            trading_enabled=False,
            account_id="account-placeholder",
        )


def test_live_adapter_must_be_connected_authenticated_and_enabled():
    with pytest.raises(LiveIntegrationUnavailable, match="health gate failed"):
        require_live_adapter(UnhealthyAdapter())


@pytest.mark.parametrize("symbol", ["EURUSD", "XAUUSD"])
def test_live_order_contract_accepts_only_supported_symbols(symbol):
    validate_live_order_request(BrokerOrderRequest(
        client_order_id="kitt-test-001",
        symbol=symbol,
        side="BUY",
        quantity=0.01,
        stop_loss=1.0,
    ))


def test_live_order_contract_rejects_unsupported_symbol():
    order = BrokerOrderRequest(
        client_order_id="kitt-test-002",
        symbol="GBPUSD",
        side="BUY",
        quantity=0.01,
        stop_loss=1.0,
    )
    with pytest.raises(ValueError, match="EURUSD or XAUUSD"):
        validate_live_order_request(order)


def test_live_order_contract_requires_stop_loss():
    order = BrokerOrderRequest(
        client_order_id="kitt-test-003",
        symbol="EURUSD",
        side="BUY",
        quantity=0.01,
    )
    with pytest.raises(ValueError, match="stop loss is mandatory"):
        validate_live_order_request(order)


def test_live_order_contract_rejects_bad_side_and_quantity():
    bad_side = BrokerOrderRequest(
        client_order_id="kitt-test-004", symbol="EURUSD", side="LONG",
        quantity=0.01, stop_loss=1.0,
    )
    with pytest.raises(ValueError, match="BUY or SELL"):
        validate_live_order_request(bad_side)

    bad_quantity = BrokerOrderRequest(
        client_order_id="kitt-test-005", symbol="EURUSD", side="BUY",
        quantity=0, stop_loss=1.0,
    )
    with pytest.raises(ValueError, match="finite positive"):
        validate_live_order_request(bad_quantity)


@pytest.mark.parametrize("quantity", [float("nan"), float("inf"), -float("inf")])
def test_live_order_contract_rejects_non_finite_quantity(quantity):
    with pytest.raises(ValueError, match="finite positive"):
        validate_live_order_request(BrokerOrderRequest(
            client_order_id="non-finite", symbol="EURUSD", side="BUY",
            quantity=quantity, stop_loss=1.0,
        ))


def market_snapshot(**overrides):
    result = {
        "symbol": "EURUSD",
        "broker_symbol": "EURUSD.raw",
        "bid": 1.10000,
        "ask": 1.10010,
        "tick_time_msc": 1_765_380_000_000,
        "trade_tick_size": 0.00001,
        "volume_min": 0.01,
        "volume_max": 100.0,
        "volume_step": 0.01,
        "trade_mode": 4,
    }
    result.update(overrides)
    return result


def valid_buy(**overrides):
    values = {
        "client_order_id": "market-preflight-001",
        "symbol": "EURUSD",
        "side": "BUY",
        "quantity": 0.02,
        "stop_loss": 1.09900,
        "take_profit": 1.10200,
    }
    values.update(overrides)
    return BrokerOrderRequest(**values)


def test_market_preflight_accepts_fresh_valid_buy_without_submitting():
    result = validate_live_order_against_market(
        valid_buy(), market_snapshot(), now=1_765_380_010.0
    )
    assert result["valid"] is True
    assert result["broker_symbol"] == "EURUSD.raw"
    assert result["preflight_only"] is True
    assert result["broker_order_submission_enabled"] is False


def test_market_preflight_rejects_stale_quote():
    with pytest.raises(ValueError, match="stale"):
        validate_live_order_against_market(
            valid_buy(), market_snapshot(), now=1_765_380_100.0
        )


def test_market_preflight_rejects_future_quote_outside_clock_tolerance():
    with pytest.raises(ValueError, match="future"):
        validate_live_order_against_market(
            valid_buy(), market_snapshot(), now=1_765_379_000.0
        )


def test_market_preflight_rejects_symbol_mapping_mismatch():
    with pytest.raises(ValueError, match="does not match"):
        validate_live_order_against_market(
            valid_buy(), market_snapshot(symbol="XAUUSD"), now=1_765_380_010.0
        )


def test_market_preflight_rejects_volume_outside_limits_or_step():
    with pytest.raises(ValueError, match="volume limits"):
        validate_live_order_against_market(
            valid_buy(quantity=100.01), market_snapshot(), now=1_765_380_010.0
        )
    with pytest.raises(ValueError, match="volume step"):
        validate_live_order_against_market(
            valid_buy(quantity=0.015), market_snapshot(), now=1_765_380_010.0
        )


@pytest.mark.parametrize(
    ("side", "stop_loss", "take_profit", "message"),
    [
        ("BUY", 1.10100, 1.10200, "BUY stop loss"),
        ("BUY", 1.09900, 1.10000, "BUY take profit"),
        ("SELL", 1.10100, 1.09900, "SELL stop loss"),
        ("SELL", 1.09900, 1.09950, "SELL stop loss"),
    ],
)
def test_market_preflight_rejects_invalid_stop_geometry(side, stop_loss, take_profit, message):
    order = BrokerOrderRequest(
        client_order_id="bad-stop",
        symbol="EURUSD",
        side=side,
        quantity=0.01,
        stop_loss=stop_loss,
        take_profit=take_profit,
    )
    with pytest.raises(ValueError, match=message):
        validate_live_order_against_market(
            order, market_snapshot(), now=1_765_380_010.0
        )


def test_market_preflight_rejects_tick_misaligned_stop():
    with pytest.raises(ValueError, match="tick size"):
        validate_live_order_against_market(
            valid_buy(stop_loss=1.099001), market_snapshot(), now=1_765_380_010.0
        )


@pytest.mark.parametrize(
    ("trade_mode", "side"),
    [(0, "BUY"), (3, "BUY"), (1, "SELL"), (2, "BUY")],
)
def test_market_preflight_respects_mt5_trade_mode(trade_mode, side):
    order = valid_buy(side=side, stop_loss=1.09900, take_profit=1.10200)
    if side == "SELL":
        order = valid_buy(side=side, stop_loss=1.10100, take_profit=1.09900)
    with pytest.raises(ValueError, match="Broker instrument"):
        validate_live_order_against_market(
            order, market_snapshot(trade_mode=trade_mode), now=1_765_380_010.0
        )

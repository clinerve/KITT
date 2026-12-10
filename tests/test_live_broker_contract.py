import pytest

from app.live.broker import (
    BrokerHealth,
    BrokerOrderRequest,
    LiveIntegrationUnavailable,
    get_live_integration_status,
    require_live_adapter,
    validate_live_order_request,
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
    with pytest.raises(ValueError, match="quantity must be positive"):
        validate_live_order_request(bad_quantity)

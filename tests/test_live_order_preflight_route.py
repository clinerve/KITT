import pytest
from fastapi import HTTPException

from app.api import live_routes


def _binding():
    return {
        "broker": "HEADWAY",
        "account_id": "6475712",
        "server_name": "Headway-Demo",
    }


def _bridge(**overrides):
    result = {
        "profile_id": "default",
        "broker": "HEADWAY",
        "account_id": "6475712",
        "server": "Headway-Demo",
        "connected": True,
        "authenticated": True,
        "instruments": [{
            "symbol": "EURUSD",
            "broker_symbol": "EURUSD",
            "bid": 1.10000,
            "ask": 1.10010,
            "tick_time_msc": 1_765_380_000_000,
            "trade_tick_size": 0.00001,
            "volume_min": 0.01,
            "volume_max": 100.0,
            "volume_step": 0.01,
            "trade_mode": 4,
            "quote_usable": True,
        }],
    }
    result.update(overrides)
    return result


def _payload(**overrides):
    values = {
        "symbol": "EURUSD",
        "side": "BUY",
        "quantity": 0.02,
        "stop_loss": 1.09900,
        "take_profit": 1.10200,
    }
    values.update(overrides)
    return live_routes.LiveOrderPreflightRequest(**values)


def test_live_order_preflight_passes_contract_checks_without_execution(monkeypatch):
    monkeypatch.setattr(live_routes, "get_profile_broker", lambda profile_id: _binding())
    monkeypatch.setattr(live_routes, "get_bridge_status", lambda profile_id: _bridge())
    monkeypatch.setattr(
        live_routes,
        "validate_live_order_against_market",
        lambda order, instrument: {
            "valid": True,
            "preflight_only": True,
            "broker_order_submission_enabled": False,
        },
    )

    result = live_routes.preflight_live_order("default", _payload())

    assert result["status"] == "preflight_passed"
    assert result["broker"] == "HEADWAY"
    assert result["account_id"] == "6475712"
    assert result["validation"]["valid"] is True
    assert result["execution_ready"] is False
    assert result["order_submission_enabled"] is False
    assert result["position_closure_enabled"] is False


@pytest.mark.parametrize(
    ("bridge", "message"),
    [
        (_bridge(connected=False), "Fresh authenticated"),
        (_bridge(authenticated=False), "Fresh authenticated"),
        (_bridge(account_id="other"), "does not match"),
        (_bridge(server="Other-Server"), "does not match"),
        (_bridge(instruments=[]), "fresh usable quote"),
        (_bridge(instruments=[{
            "symbol": "EURUSD", "quote_usable": False,
        }]), "fresh usable quote"),
    ],
)
def test_live_order_preflight_fails_closed_on_untrusted_bridge(monkeypatch, bridge, message):
    monkeypatch.setattr(live_routes, "get_profile_broker", lambda profile_id: _binding())
    monkeypatch.setattr(live_routes, "get_bridge_status", lambda profile_id: bridge)
    with pytest.raises(HTTPException) as error:
        live_routes.preflight_live_order("default", _payload())
    assert error.value.status_code == 409
    assert message.lower() in str(error.value.detail).lower()


def test_live_order_preflight_requires_complete_profile_binding(monkeypatch):
    monkeypatch.setattr(live_routes, "get_profile_broker", lambda profile_id: {})
    monkeypatch.setattr(
        live_routes,
        "get_bridge_status",
        lambda profile_id: pytest.fail("Bridge must not be queried without a selected account."),
    )
    with pytest.raises(HTTPException) as error:
        live_routes.preflight_live_order("default", _payload())
    assert error.value.status_code == 409


def test_live_order_preflight_maps_invalid_market_contract_to_unprocessable(monkeypatch):
    monkeypatch.setattr(live_routes, "get_profile_broker", lambda profile_id: _binding())
    monkeypatch.setattr(live_routes, "get_bridge_status", lambda profile_id: _bridge())
    monkeypatch.setattr(
        live_routes,
        "validate_live_order_against_market",
        lambda order, instrument: (_ for _ in ()).throw(ValueError("Broker quote is stale.")),
    )
    with pytest.raises(HTTPException) as error:
        live_routes.preflight_live_order("default", _payload())
    assert error.value.status_code == 422
    assert "stale" in str(error.value.detail).lower()


def test_live_order_preflight_never_calls_order_submission(monkeypatch):
    monkeypatch.setattr(live_routes, "get_profile_broker", lambda profile_id: _binding())
    monkeypatch.setattr(live_routes, "get_bridge_status", lambda profile_id: _bridge())
    monkeypatch.setattr(
        live_routes,
        "validate_live_order_against_market",
        lambda order, instrument: {"valid": True, "preflight_only": True},
    )
    monkeypatch.setattr(
        live_routes,
        "submit_live_order",
        lambda: pytest.fail("Preflight must never invoke the order submission endpoint."),
    )
    result = live_routes.preflight_live_order("default", _payload())
    assert result["order_submission_enabled"] is False

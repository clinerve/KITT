"""Fail-closed broker contract. No broker is considered connected by default.

Concrete adapters must implement authentication, account identity checks,
order submission, order lookup, position lookup and reconciliation. Secrets
are deliberately not read or persisted by this module.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import time
from typing import Any, Protocol, runtime_checkable

SUPPORTED_LIVE_SYMBOLS = frozenset({"EURUSD", "XAUUSD"})


class LiveIntegrationUnavailable(RuntimeError):
    """Raised when an operation requires a configured, verified broker."""


@dataclass(frozen=True)
class BrokerHealth:
    connected: bool
    authenticated: bool
    trading_enabled: bool
    broker: str | None = None
    account_id: str | None = None
    message: str = "Broker adapter is not configured."


@dataclass(frozen=True)
class BrokerAccountSnapshot:
    broker: str
    account_id: str
    currency: str
    balance: float
    equity: float
    margin_used: float
    free_margin: float
    is_demo: bool


@dataclass(frozen=True)
class BrokerOrderRequest:
    client_order_id: str
    symbol: str
    side: str
    quantity: float
    order_type: str = "MARKET"
    stop_loss: float | None = None
    take_profit: float | None = None


@dataclass(frozen=True)
class BrokerOrderResult:
    broker_order_id: str
    client_order_id: str
    status: str
    filled_quantity: float = 0.0
    average_fill_price: float | None = None
    message: str | None = None


@runtime_checkable
class BrokerAdapter(Protocol):
    """Required contract for a future broker-specific implementation."""

    def health(self) -> BrokerHealth: ...

    def account_snapshot(self) -> BrokerAccountSnapshot: ...

    def submit_order(self, order: BrokerOrderRequest) -> BrokerOrderResult: ...

    def get_order(self, broker_order_id: str) -> BrokerOrderResult: ...

    def list_positions(self) -> list[dict[str, Any]]: ...

    def reconcile(self) -> dict[str, Any]: ...


def get_live_integration_status() -> dict[str, Any]:
    """Return truthful capability status without probing or fabricating a broker."""
    return {
        "environment": "LIVE",
        "status": "ENABLED_NOT_CONNECTED",
        "live_capability_enabled": True,
        "environment_selectable": True,
        "execution_ready": False,
        "broker": None,
        "adapter_configured": False,
        "authenticated": False,
        "account_verified": False,
        "trading_enabled": False,
        "order_submission_enabled": False,
        "supported_instruments": sorted(SUPPORTED_LIVE_SYMBOLS),
        "required_capabilities": [
            "broker_authentication",
            "account_identity_verification",
            "account_snapshot",
            "market_order_submission",
            "order_status_lookup",
            "open_position_lookup",
            "trade_history_lookup",
            "idempotent_client_order_ids",
            "account_and_position_reconciliation",
            "broker_side_stop_loss_and_take_profit_verification",
            "live_risk_gate",
            "audit_log",
        ],
        "blocked_reasons": [
            "LIVE mode is enabled, but no broker account is connected.",
            "Exness and Headway execution adapters are not yet implemented.",
            "No authenticated broker account has been verified.",
            "Live risk, order lifecycle and reconciliation gates are not active.",
        ],
        "credential_policy": "Credentials must be supplied through deployment secrets; never commit them to the repository.",
    }


def require_live_adapter(adapter: BrokerAdapter | None) -> BrokerAdapter:
    """Reject every LIVE operation unless a concrete adapter passes health gates."""
    if adapter is None:
        raise LiveIntegrationUnavailable("LIVE broker adapter is not configured.")

    health = adapter.health()
    if not (health.connected and health.authenticated and health.trading_enabled):
        raise LiveIntegrationUnavailable(
            "LIVE broker health gate failed: connection, authentication and "
            "trading permission must all be verified."
        )
    if not health.account_id:
        raise LiveIntegrationUnavailable(
            "LIVE broker account identity has not been verified."
        )
    return adapter


def validate_live_order_request(order: BrokerOrderRequest) -> None:
    """Validate the narrow instrument/order contract before broker risk checks."""
    if order.symbol not in SUPPORTED_LIVE_SYMBOLS:
        raise ValueError("LIVE instrument must be EURUSD or XAUUSD.")
    if order.side not in {"BUY", "SELL"}:
        raise ValueError("LIVE order side must be BUY or SELL.")
    if order.order_type != "MARKET":
        raise ValueError("Only MARKET orders are supported by the initial LIVE contract.")
    if not order.client_order_id or not order.client_order_id.strip() or len(order.client_order_id) > 100:
        raise ValueError("A unique client order ID is required.")
    if isinstance(order.quantity, bool) or not math.isfinite(order.quantity) or order.quantity <= 0:
        raise ValueError("LIVE order quantity must be a finite positive number.")
    if order.stop_loss is None:
        raise ValueError("A broker-side stop loss is mandatory for LIVE orders.")
    if isinstance(order.stop_loss, bool) or not math.isfinite(order.stop_loss) or order.stop_loss <= 0:
        raise ValueError("LIVE stop loss must be a finite positive number.")
    if order.take_profit is not None and (
        isinstance(order.take_profit, bool)
        or not math.isfinite(order.take_profit)
        or order.take_profit <= 0
    ):
        raise ValueError("LIVE take profit must be a finite positive number when supplied.")


def validate_live_order_against_market(
    order: BrokerOrderRequest,
    instrument: dict[str, Any],
    *,
    now: float | None = None,
    max_quote_age_seconds: float = 30.0,
) -> dict[str, Any]:
    """Validate a market order against the exact fresh MT5 instrument snapshot.

    This is a pre-submission contract only. It does not authorize an order,
    replace account/risk checks, or submit anything to a broker.
    """
    validate_live_order_request(order)
    if instrument.get("symbol") != order.symbol:
        raise ValueError("LIVE order symbol does not match the selected broker instrument.")
    if not instrument.get("broker_symbol"):
        raise ValueError("Broker-specific symbol mapping is missing.")

    required = (
        "bid", "ask", "tick_time_msc", "trade_tick_size",
        "volume_min", "volume_max", "volume_step",
    )
    values: dict[str, float] = {}
    for field in required:
        try:
            value = float(instrument[field])
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"Broker instrument field {field} is missing or invalid.") from error
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"Broker instrument field {field} must be finite and positive.")
        values[field] = value

    bid, ask = values["bid"], values["ask"]
    if ask < bid:
        raise ValueError("Broker bid/ask snapshot is invalid.")
    tick_size = values["trade_tick_size"]
    volume_min, volume_max, volume_step = (
        values["volume_min"], values["volume_max"], values["volume_step"]
    )
    if volume_min > volume_max or volume_step > volume_max:
        raise ValueError("Broker volume constraints are inconsistent.")

    current_time = time.time() if now is None else float(now)
    quote_age = current_time - values["tick_time_msc"] / 1000.0
    if not math.isfinite(quote_age) or quote_age < -60:
        raise ValueError("Broker quote timestamp is invalid or too far in the future.")
    if quote_age > max_quote_age_seconds:
        raise ValueError("Broker quote is stale; LIVE order preflight rejected.")

    quantity = float(order.quantity)
    if quantity < volume_min or quantity > volume_max:
        raise ValueError("LIVE order quantity is outside broker volume limits.")
    volume_steps = quantity / volume_step
    if not math.isclose(volume_steps, round(volume_steps), rel_tol=0.0, abs_tol=1e-7):
        raise ValueError("LIVE order quantity does not match the broker volume step.")

    trade_mode = instrument.get("trade_mode")
    if trade_mode is not None:
        trade_mode = int(trade_mode)
        if trade_mode == 0 or trade_mode == 3:
            raise ValueError("Broker instrument is not accepting new trades.")
        if trade_mode == 1 and order.side == "SELL":
            raise ValueError("Broker instrument is configured long-only.")
        if trade_mode == 2 and order.side == "BUY":
            raise ValueError("Broker instrument is configured short-only.")

    stop_loss = float(order.stop_loss)
    take_profit = float(order.take_profit) if order.take_profit is not None else None
    if order.side == "BUY":
        if stop_loss >= bid:
            raise ValueError("BUY stop loss must be below the current bid.")
        if take_profit is not None and take_profit <= ask:
            raise ValueError("BUY take profit must be above the current ask.")
    else:
        if stop_loss <= ask:
            raise ValueError("SELL stop loss must be above the current ask.")
        if take_profit is not None and take_profit >= bid:
            raise ValueError("SELL take profit must be below the current bid.")

    for label, price in (("stop loss", stop_loss), ("take profit", take_profit)):
        if price is not None and not math.isclose(
            price / tick_size, round(price / tick_size), rel_tol=0.0, abs_tol=1e-6
        ):
            raise ValueError(f"LIVE {label} does not align to broker tick size.")

    return {
        "valid": True,
        "symbol": order.symbol,
        "broker_symbol": instrument["broker_symbol"],
        "side": order.side,
        "quantity": quantity,
        "quote_age_seconds": round(quote_age, 3),
        "spread": round(ask - bid, 10),
        "broker_order_submission_enabled": False,
        "preflight_only": True,
    }

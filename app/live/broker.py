"""Fail-closed broker contract. No broker is considered connected by default.

Concrete adapters must implement authentication, account identity checks,
order submission, order lookup, position lookup and reconciliation. Secrets
are deliberately not read or persisted by this module.
"""

from __future__ import annotations

from dataclasses import dataclass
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
    if not order.client_order_id or len(order.client_order_id) > 100:
        raise ValueError("A unique client order ID is required.")
    if isinstance(order.quantity, bool) or order.quantity <= 0:
        raise ValueError("LIVE order quantity must be positive.")
    if order.stop_loss is None:
        raise ValueError("A broker-side stop loss is mandatory for LIVE orders.")
    if order.stop_loss <= 0:
        raise ValueError("LIVE stop loss must be positive.")
    if order.take_profit is not None and order.take_profit <= 0:
        raise ValueError("LIVE take profit must be positive when supplied.")

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, ConfigDict, model_validator
from typing import Any, Literal
import math
from datetime import datetime, timezone
from app.core.config import settings
from app.live.broker import (
    BrokerOrderRequest, get_live_integration_status,
    validate_live_order_against_market,
)
from app.live.bridge import (
    BridgeAuthenticationError, consume_bridge_nonce, get_bridge_deal_history,
    get_bridge_market_status, get_bridge_status, record_bridge_heartbeat,
    verify_bridge_signature, record_bridge_quote_tick,
)
from app.services.market_sessions import (get_market_session, get_market_session_from_bridge, record_market_session_state, record_market_recovery_evidence)
from app.live.accounts import (DEFAULT_PROFILE_ID, bind_profile_broker, get_profile_broker,
                               list_broker_options, unbind_profile_broker)
from app.live.pairing import (
    create_terminal_discovery, list_pending_terminal_discoveries,
    approve_terminal_discovery, reject_terminal_discovery,
)
from app.services.mt5_candle_sync import sync_mt5_candle_batches
from app.services.market_data import get_market_data
from app.services.setup_engine import market_data_freshness
from app.services.quick_session_ownership import reconcile_active_quick_broker_sessions
from app.services.long_trading_ownership import (arm_live_long_execution, read_live_long_execution_permission, reconcile_long_position_ledger, bind_long_trading_account, get_long_trading_ownership, read_long_trading_risk_limits, set_long_trading_risk_limits, read_long_trading_activation, set_long_trading_activation)
from app.live.signal_delivery import acknowledge_signal, poll_signals
from app.live.account_risk import evaluate_account_wide_risk
from app.live.protective_stops import audit_protective_stops
from app.live.execution_commands import (
    acknowledge_demo_execution_command, poll_demo_execution_commands,
    reconcile_demo_execution_commands, get_execution_command_reconciliation_status,
    queue_demo_position_management, arm_live_quick_execution,
    read_live_quick_execution_permission,
    queue_long_trading_entry, queue_long_position_management,
)

router = APIRouter(prefix="/live-api", tags=["KITT LIVE Integration"])

class TerminalDiscoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    broker: Literal["EXNESS", "HEADWAY"]
    account_id: str = Field(min_length=1, max_length=120)
    terminal_id: str = Field(min_length=16, max_length=128)
    server: str = Field(min_length=1, max_length=120)
    account_trade_mode: Literal["DEMO", "CONTEST", "REAL", "UNKNOWN"] = "UNKNOWN"
    platform: Literal["MT5"] = "MT5"


class TerminalPairingDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=32, max_length=64)


class BrokerBindingRequest(BaseModel):
    broker: str
    account_id: str = Field(min_length=1, max_length=120)
    server_name: str | None = Field(default=None, max_length=120)
    replace_existing: bool = False


class LiveOrderPreflightRequest(BaseModel):
    symbol: Literal["EURUSD", "XAUUSD"]
    side: Literal["BUY", "SELL"]
    quantity: float = Field(gt=0, allow_inf_nan=False)
    stop_loss: float = Field(gt=0, allow_inf_nan=False)
    take_profit: float | None = Field(default=None, gt=0, allow_inf_nan=False)

class InstrumentSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    symbol: Literal["EURUSD", "XAUUSD"]
    broker_symbol: str = Field(min_length=1, max_length=40)
    bid: float
    ask: float
    tick_time_msc: int = Field(gt=0)
    digits: int = Field(ge=0, le=10)
    point: float = Field(gt=0)
    trade_tick_size: float = Field(gt=0)
    trade_tick_value: float = Field(gt=0)
    trade_tick_value_profit: float | None = Field(default=None, gt=0)
    trade_tick_value_loss: float | None = Field(default=None, gt=0)
    contract_size: float | None = Field(default=None, gt=0)
    margin_per_lot_buy: float | None = Field(default=None, gt=0)
    margin_per_lot_sell: float | None = Field(default=None, gt=0)
    currency_profit: str | None = Field(default=None, max_length=12)
    currency_margin: str | None = Field(default=None, max_length=12)
    volume_min: float = Field(gt=0)
    volume_max: float = Field(gt=0)
    volume_step: float = Field(gt=0)
    trade_mode: int
    visible: bool
    trade_session_known: bool = False
    trade_session_open: bool | None = None

    @model_validator(mode="after")
    def validate_quote_and_volume(self):
        values = (self.bid, self.ask, self.point, self.trade_tick_size,
                  self.trade_tick_value, self.volume_min, self.volume_max, self.volume_step)
        optional_values = (
            self.trade_tick_value_profit, self.trade_tick_value_loss, self.contract_size,
            self.margin_per_lot_buy, self.margin_per_lot_sell
        )
        if not all(math.isfinite(value) for value in values):
            raise ValueError("Instrument quote and trading specifications must be finite.")
        if not all(value is None or math.isfinite(value) for value in optional_values):
            raise ValueError("Optional instrument contract metadata must be finite.")
        if self.bid <= 0 or self.ask < self.bid:
            raise ValueError("Instrument bid/ask quote is invalid.")
        if self.volume_min > self.volume_max or self.volume_step > self.volume_max:
            raise ValueError("Instrument volume constraints are inconsistent.")
        if self.trade_session_known and self.trade_session_open is None:
            raise ValueError("A known broker trade session must include its open/closed state.")
        return self


class BridgeQuoteTickRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    broker: Literal["EXNESS", "HEADWAY"]
    account_id: str = Field(min_length=1, max_length=120)
    terminal_id: str = Field(min_length=16, max_length=128)
    server_name: str = Field(min_length=1, max_length=120)
    symbol: Literal["EURUSD", "XAUUSD"]
    broker_symbol: str = Field(min_length=1, max_length=40)
    bid: float = Field(gt=0, allow_inf_nan=False)
    ask: float = Field(gt=0, allow_inf_nan=False)
    tick_time_msc: int = Field(gt=0)
    # Current, still-forming M1 bar. These values are sourced directly from MT5
    # on the one-second quote lane; closed history remains separate.
    m1_candle_time_msc: int | None = Field(default=None, gt=0)
    m1_open: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    m1_high: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    m1_low: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    m1_close: float | None = Field(default=None, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_quote(self):
        if not math.isfinite(self.bid) or not math.isfinite(self.ask) or self.ask < self.bid:
            raise ValueError("Quote tick bid/ask values are invalid.")
        candle_values = (
            self.m1_candle_time_msc, self.m1_open, self.m1_high,
            self.m1_low, self.m1_close,
        )
        if any(value is not None for value in candle_values):
            if any(value is None for value in candle_values):
                raise ValueError("Current M1 candle telemetry must include timestamp and complete OHLC values.")
            if self.m1_candle_time_msc > self.tick_time_msc:
                raise ValueError("Current M1 candle cannot start after its quote tick.")
            if self.tick_time_msc - self.m1_candle_time_msc > 62_000:
                raise ValueError("Current M1 candle timestamp is stale relative to its quote tick.")
            if self.m1_high < max(self.m1_open, self.m1_close, self.m1_low):
                raise ValueError("Current M1 candle high is below its OHLC values.")
            if self.m1_low > min(self.m1_open, self.m1_close):
                raise ValueError("Current M1 candle low is above its OHLC values.")
        return self


class MT5PositionSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticket: str = Field(min_length=1, max_length=32)
    position_id: str = Field(min_length=1, max_length=32)
    symbol: Literal["EURUSD", "XAUUSD"]
    direction: Literal["BUY", "SELL"]
    volume: float = Field(gt=0)
    price_open: float = Field(gt=0)
    price_current: float = Field(gt=0)
    profit: float
    swap: float
    stop_loss: float | None = Field(default=None, ge=0)
    take_profit: float | None = Field(default=None, ge=0)
    magic: int
    comment: str = Field(default="", max_length=128)
    opened_at_msc: int = Field(gt=0)

    @model_validator(mode="after")
    def validate_position_values(self):
        values = (self.volume, self.price_open, self.price_current, self.profit, self.swap)
        if not all(math.isfinite(value) for value in values):
            raise ValueError("MT5 position values must be finite.")
        if self.stop_loss is not None and not math.isfinite(self.stop_loss):
            raise ValueError("MT5 position stop loss must be finite.")
        if self.take_profit is not None and not math.isfinite(self.take_profit):
            raise ValueError("MT5 position take profit must be finite.")
        return self


class MT5DealSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticket: str = Field(min_length=1, max_length=32)
    position_id: str = Field(min_length=1, max_length=32)
    symbol: Literal["EURUSD", "XAUUSD"]
    direction: Literal["BUY", "SELL"]
    entry: Literal["IN", "OUT", "INOUT", "OUT_BY"]
    volume: float = Field(gt=0)
    price: float = Field(gt=0)
    profit: float
    commission: float
    swap: float
    fee: float
    magic: int
    comment: str = Field(default="", max_length=128)
    time_msc: int = Field(gt=0)

    @model_validator(mode="after")
    def validate_deal_values(self):
        values = (self.volume, self.price, self.profit, self.commission, self.swap, self.fee)
        if not all(math.isfinite(value) for value in values):
            raise ValueError("MT5 deal values must be finite.")
        return self


class MT5Candle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    timestamp: int = Field(gt=0)
    open: float = Field(gt=0)
    high: float = Field(gt=0)
    low: float = Field(gt=0)
    close: float = Field(gt=0)
    volume: float = Field(ge=0)

    @model_validator(mode="after")
    def validate_candle_values(self):
        values = (self.open, self.high, self.low, self.close, self.volume)
        if not all(math.isfinite(value) for value in values):
            raise ValueError("MT5 candle values must be finite.")
        if self.high < max(self.open, self.close, self.low):
            raise ValueError("MT5 candle high is inconsistent.")
        if self.low > min(self.open, self.close, self.high):
            raise ValueError("MT5 candle low is inconsistent.")
        return self


class MT5CandleBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    symbol: Literal["EURUSD", "XAUUSD"]
    timeframe: Literal["M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"]
    candles: list[MT5Candle] = Field(min_length=30, max_length=500)

    @model_validator(mode="after")
    def validate_order(self):
        timestamps = [item.timestamp for item in self.candles]
        if any(right <= left for left, right in zip(timestamps, timestamps[1:])):
            raise ValueError("MT5 candle timestamps must be strictly increasing.")
        return self




class SignalPollRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=10, ge=1, le=20)
    terminal_id: str = Field(min_length=16, max_length=128)


class SignalAcknowledgementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    signal_id: str = Field(min_length=1, max_length=64)
    terminal_id: str = Field(min_length=16, max_length=128)
    outcome: Literal["RECEIVED", "REJECTED"]
    reason: str = Field(default="", max_length=240)

class PositionManagementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["MODIFY", "CLOSE"]
    position_ticket: str = Field(min_length=1, max_length=32)
    stop_loss: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    take_profit: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    close_volume: float | None = Field(default=None, gt=0, allow_inf_nan=False)


class LiveQuickExecutionArmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm_live_risk: bool
    risk_percent: float = Field(default=0.25, ge=0.01, le=0.25, allow_inf_nan=False)


class LongExecutionQueueRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    signal_id: str = Field(min_length=1, max_length=64)

class LiveLongExecutionArmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm_live_risk: bool
    risk_percent: float = Field(default=0.25, ge=0.01, le=0.25, allow_inf_nan=False)


class LongActivationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


class LongRiskLimitsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    risk_percent: float = Field(ge=0.01, le=0.50, allow_inf_nan=False)
    max_positions: int = Field(ge=1, le=10)
    max_total_risk_percent: float = Field(default=1.0, ge=0.01, le=2.0, allow_inf_nan=False)


class ExecutionCommandPollRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    terminal_id: str = Field(min_length=1, max_length=128)
    limit: int = Field(default=1, ge=1, le=5)


class ExecutionCommandAcknowledgementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    command_id: str = Field(min_length=1, max_length=64)
    terminal_id: str = Field(min_length=1, max_length=128)
    outcome: Literal["EXECUTED", "REJECTED", "UNKNOWN"]
    terminal_ticket: str = Field(default="", max_length=32)
    fill_price: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    filled_volume: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    retcode: int | None = None
    reason: str = Field(default="", max_length=240)


class BrokerMarketSessionSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    symbol: Literal["EURUSD", "XAUUSD"]
    broker_symbol: str = Field(min_length=1, max_length=40)
    schedule_known: bool = Field(strict=True)
    session_open: bool | None = Field(default=None, strict=True)
    server_time_msc: int = Field(gt=0, strict=True)
    symbol_trade_mode: int | None = Field(default=None, ge=0, le=4, strict=True)
    schedule_source: Literal["MT5_SYMBOL_SESSIONS"] = "MT5_SYMBOL_SESSIONS"

    @model_validator(mode="after")
    def validate_session_evidence(self):
        if self.schedule_known and self.session_open is None:
            raise ValueError("Known MT5 session schedules must report open or closed.")
        if not self.schedule_known and self.session_open is not None:
            raise ValueError("Unknown MT5 session schedules cannot claim open or closed.")
        return self


class BridgeHeartbeatRequest(BaseModel):
    broker: Literal["EXNESS", "HEADWAY"]
    account_id: str = Field(min_length=1, max_length=120)
    terminal_id: str = Field(default="", max_length=128)
    terminal_connected: bool
    authenticated: bool
    trading_allowed: bool = False
    # New-entry capabilities reported by the attached EA; legacy clients default disarmed.
    broker_entry_armed: bool = False
    demo_entry_armed: bool = False  # Legacy telemetry compatibility.
    live_entry_capable: bool = False  # Legacy telemetry compatibility.
    live_long_entry_capable: bool = False
    account_trade_mode: Literal["DEMO", "CONTEST", "REAL", "UNKNOWN"] = "UNKNOWN"
    account_currency: str | None = Field(default=None, max_length=12)
    balance: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    equity: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    used_margin: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    free_margin: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    leverage: int | None = Field(default=None, gt=0, le=5000)
    server: str | None = Field(default=None, max_length=120)
    platform: Literal["MT5"] = "MT5"
    instruments: list[InstrumentSnapshot] = Field(default_factory=list, max_length=2)
    # Independent of quotes: MT5 must report scheduled sessions even when no tick exists.
    market_sessions: list[BrokerMarketSessionSnapshot] = Field(default_factory=list, max_length=2)
    instrument_errors: dict[str, str] = Field(default_factory=dict)
    candle_batches: list[MT5CandleBatch] = Field(default_factory=list, max_length=18)
    positions: list[MT5PositionSnapshot] = Field(default_factory=list, max_length=500)
    # Default closed for legacy EAs that do not report snapshot completeness.
    positions_truncated: bool = True
    deals: list[MT5DealSnapshot] = Field(default_factory=list, max_length=500)
    # Independent rotating backfill lane; shares the same idempotent broker deal identity.
    audit_deals: list[MT5DealSnapshot] = Field(default_factory=list, max_length=500)
    deal_history_audit_truncated: bool = True
    # Explicit scope of the rotating audit scan; zero means legacy/unknown.
    deal_history_audit_lookback_hours: int = Field(default=0, ge=0, le=2160)
    # Legacy EAs do not prove that their broker deal-history window is complete.
    deal_history_truncated: bool = True

    @model_validator(mode="after")
    def validate_candle_batch_keys(self):
        session_symbols = [item.symbol for item in self.market_sessions]
        if len(session_symbols) != len(set(session_symbols)):
            raise ValueError("Heartbeat contains duplicate broker market-session symbols.")
        if self.market_sessions and not (self.authenticated and self.terminal_connected):
            raise ValueError("Disconnected or unauthenticated heartbeats cannot report broker session schedules.")
        candle_groups: dict[tuple[str, str], list[MT5CandleBatch]] = {}
        for batch in self.candle_batches:
            candle_groups.setdefault((batch.symbol, batch.timeframe), []).append(batch)
        for (symbol, timeframe), grouped in candle_groups.items():
            if len(grouped) > 1:
                # Current M5 window and historical backfill page are separate batches.
                if timeframe != "M5" or len(grouped) != 2:
                    raise ValueError("Only two non-overlapping M5 batches per instrument are allowed.")
                ranges = sorted(
                    (batch.candles[0].timestamp, batch.candles[-1].timestamp)
                    for batch in grouped
                )
                if ranges[1][0] <= ranges[0][1]:
                    raise ValueError(f"{symbol} M5 current and historical candle batches must not overlap.")
        tickets = [item.ticket for item in self.positions]
        if len(tickets) != len(set(tickets)):
            raise ValueError("Heartbeat contains duplicate open-position tickets.")
        if self.positions and not (self.authenticated and self.terminal_connected):
            raise ValueError("Disconnected or unauthenticated bridge heartbeats cannot report positions.")
        deal_tickets = [item.ticket for item in self.deals]
        audit_tickets = [item.ticket for item in self.audit_deals]
        if len(deal_tickets) != len(set(deal_tickets)):
            raise ValueError("Heartbeat contains duplicate deal tickets.")
        if len(audit_tickets) != len(set(audit_tickets)):
            raise ValueError("Heartbeat contains duplicate audit deal tickets.")
        if (self.deals or self.audit_deals) and not (self.authenticated and self.terminal_connected):
            raise ValueError("Disconnected or unauthenticated bridge heartbeats cannot report deal history.")
        return self

@router.get("/status")
def live_integration_status():
    return {"status": "success", "integration": get_live_integration_status()}

@router.post("/preflight")
def live_preflight():
    integration = get_live_integration_status()
    return {
        "status": "not_ready",
        "capability_enabled": integration.get("live_capability_enabled", False),
        "ready": False,
        "execution_ready": False,
        "order_submission_enabled": False,
        "blocked_reasons": integration.get("blocked_reasons", []),
        "integration": integration,
    }

@router.get("/brokers")
def broker_options():
    return {"status": "success", **list_broker_options()}

@router.post("/profiles/{profile_id}/bridge/discovery")
async def discover_mt5_terminal(profile_id: str, payload: TerminalDiscoveryRequest, request: Request):
    """Accept signed MT5 identity and automatically pair telemetry without enabling execution."""
    await _authenticate_signal_request(profile_id, request)
    try:
        pending = create_terminal_discovery(profile_id, payload.model_dump())
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        "status": "paired" if pending.get("state") == "APPROVED" else "pending_approval",
        "state": pending["state"],
        "discovery": pending,
        "order_submission_enabled": False,
    }


@router.get("/profiles/{profile_id}/bridge/discovery/pending")
def read_pending_mt5_discoveries(profile_id: str):
    # Dashboard session middleware protects this private account-identity view.
    return {"status": "success", "discoveries": list_pending_terminal_discoveries(profile_id)}


@router.post("/profiles/{profile_id}/bridge/discovery/approve")
def approve_mt5_discovery(profile_id: str, payload: TerminalPairingDecisionRequest):
    # Dashboard session and CSRF middleware authorize this operator decision.
    try:
        binding = approve_terminal_discovery(profile_id, payload.request_id)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"status": "success", "binding": binding, "order_submission_enabled": False}


@router.post("/profiles/{profile_id}/bridge/discovery/reject")
def reject_mt5_discovery(profile_id: str, payload: TerminalPairingDecisionRequest):
    # Dashboard session and CSRF middleware authorize this operator decision.
    try:
        return {"status": "success", **reject_terminal_discovery(profile_id, payload.request_id)}
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.get("/profiles/{profile_id}/broker")
def read_profile_broker(profile_id: str = DEFAULT_PROFILE_ID):
    return {"status": "success", "binding": get_profile_broker(profile_id)}

@router.put("/profiles/{profile_id}/broker")
def select_profile_broker(profile_id: str, payload: BrokerBindingRequest):
    # Account identity must originate from the authenticated MT5 terminal.
    # Keep this legacy route fail-closed rather than allowing manual binding
    # to bypass signed terminal discovery and automatic identity pairing.
    raise HTTPException(
        status_code=409,
        detail="Manual broker binding is disabled. Log in through MT5 and allow its signed terminal discovery; KITT automatically pairs the verified account for telemetry.",
    )


@router.delete("/profiles/{profile_id}/broker")
def clear_profile_broker(profile_id: str):
    """Safely release a broker binding for an explicit account switch."""
    try:
        binding = unbind_profile_broker(profile_id)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"status": "success", "binding": binding,
            "message": "Broker binding released. Log in to the intended MT5 account; KITT will automatically pair its authenticated terminal discovery for telemetry."}


@router.get("/profiles/{profile_id}/quick-execution/permission")
def read_quick_execution_permission(profile_id: str):
    return {"status": "success", **read_live_quick_execution_permission(profile_id)}


@router.put("/profiles/{profile_id}/quick-execution/permission")
def set_quick_execution_permission(profile_id: str, payload: LiveQuickExecutionArmRequest):
    if payload.confirm_live_risk is not True:
        raise HTTPException(status_code=409, detail="Explicit live-risk confirmation is required.")
    try:
        permission = arm_live_quick_execution(profile_id, risk_percent=payload.risk_percent, armed=True)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"status": "success", "permission": permission}


@router.get("/profiles/{profile_id}/long-execution/permission")
def read_long_execution_permission(profile_id: str):
    try:
        return {"status": "success", "permission": read_live_long_execution_permission(profile_id)}
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.get("/profiles/{profile_id}/long-execution/activation")
def read_long_execution_activation(profile_id: str):
    try:
        return {"status": "success", "activation": read_long_trading_activation(profile_id)}
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error

@router.put("/profiles/{profile_id}/long-execution/activation")
def update_long_execution_activation(profile_id: str, payload: LongActivationRequest):
    try:
        activation = set_long_trading_activation(profile_id, enabled=payload.enabled)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"status": "success", "activation": activation}


@router.get("/profiles/{profile_id}/long-execution/ownership")
def read_long_execution_ownership(profile_id: str):
    return {"status": "success", "ownership": get_long_trading_ownership(profile_id)}

@router.post("/profiles/{profile_id}/long-execution/ownership/bind")
def bind_long_execution_ownership(profile_id: str):
    try:
        ownership = bind_long_trading_account(profile_id)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"status": "success", "ownership": ownership}

@router.get("/profiles/{profile_id}/long-execution/risk-limits")
def read_long_execution_risk_limits(profile_id: str):
    try:
        limits = read_long_trading_risk_limits(profile_id)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"status": "success", "risk_limits": limits}

@router.put("/profiles/{profile_id}/long-execution/risk-limits")
def update_long_execution_risk_limits(profile_id: str, payload: LongRiskLimitsRequest):
    try:
        limits = set_long_trading_risk_limits(
            profile_id, risk_percent=payload.risk_percent,
            max_positions=payload.max_positions,
            max_total_risk_percent=payload.max_total_risk_percent,
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"status": "success", "risk_limits": limits}

@router.post("/profiles/{profile_id}/long-execution/permission")
def arm_long_execution_permission(profile_id: str, payload: LiveLongExecutionArmRequest):
    if payload.confirm_live_risk is not True:
        raise HTTPException(status_code=409, detail="Explicit Long Live-risk confirmation is required.")
    try:
        permission = arm_live_long_execution(profile_id, armed=True, risk_percent=payload.risk_percent)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"status": "success", "permission": permission}

@router.delete("/profiles/{profile_id}/long-execution/permission")
def disarm_long_execution_permission(profile_id: str):
    try:
        return {"status": "success", **arm_live_long_execution(profile_id, armed=False)}
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error

@router.post("/profiles/{profile_id}/long-execution/positions/manage")
async def manage_long_position(profile_id: str, payload: PositionManagementRequest, request: Request):
    await _authenticate_signal_request(profile_id, request)
    try:
        command = queue_long_position_management(
            profile_id, action=payload.action, position_ticket=payload.position_ticket,
            stop_loss=payload.stop_loss, take_profit=payload.take_profit,
            close_volume=payload.close_volume,
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"status": "accepted", "command": command, "owner_strategy": "LONG"}

@router.post("/profiles/{profile_id}/long-execution/queue")
async def queue_long_execution(profile_id: str, payload: LongExecutionQueueRequest, request: Request):
    await _authenticate_signal_request(profile_id, request)
    try:
        command = queue_long_trading_entry(profile_id, payload.signal_id)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"status": "accepted", "command": command, "owner_strategy": "LONG"}

@router.delete("/profiles/{profile_id}/quick-execution/permission")
def disarm_quick_execution_permission(profile_id: str):
    try:
        return {"status": "success", **arm_live_quick_execution(profile_id, armed=False)}
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.get("/profiles/{profile_id}/bridge/status")
def read_bridge_status(profile_id: str):
    return {"status": "success", "bridge": get_bridge_status(profile_id)}

@router.get("/profiles/{profile_id}/market")
def read_bridge_market_status(profile_id: str):
    return {"status": "success", "market": get_bridge_market_status(profile_id)}


@router.get("/profiles/{profile_id}/bridge/deals")
def read_bridge_deal_history(profile_id: str, limit: int = 500):
    try:
        return {"status": "success", "history": get_bridge_deal_history(profile_id, limit)}
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


def recovery_owner_requirements(
    long_required: bool, quick_ready: bool, long_ready: bool,
) -> dict[str, Any]:
    """Report the preferred owner while requiring every applicable ledger."""
    owner = "LONG" if long_required else "QUICK"
    # Quick and Long can own positions concurrently. The selected owner is
    # descriptive only; recovery is ready only when both independent ledgers
    # have reconciled (an inactive strategy reports ready when it has no work).
    return {
        "active_strategy_owner": owner,
        "active_owner_reconciliation_ready": bool(
            quick_ready and (long_ready if long_required else True)
        ),
        "quick_reconciliation_required": True,
        "long_reconciliation_required": long_required,
    }


def broker_deal_history_is_complete(payload: BridgeHeartbeatRequest, history: dict[str, Any]) -> bool:
    """Require complete forward history and a full 90-day independent audit horizon."""
    deal_count = int(history.get("deal_count") or 0)
    deals = history.get("deals") or []
    audit_lookback_hours = int(history.get("deal_history_audit_lookback_hours") or 0)
    return (
        not payload.deal_history_truncated
        and not payload.deal_history_audit_truncated
        and not history.get("deal_history_truncated", True)
        and not history.get("deal_history_audit_truncated", True)
        and payload.deal_history_audit_lookback_hours >= 2160
        and audit_lookback_hours >= 2160
        and deal_count <= 10000
        and len(deals) == deal_count
    )


@router.post("/profiles/{profile_id}/bridge/quote")
async def bridge_quote_tick(profile_id: str, payload: BridgeQuoteTickRequest, request: Request):
    """Accept a small signed quote update without resending account/deal telemetry."""
    timestamp = request.headers.get("X-KITT-Timestamp", "")
    nonce = request.headers.get("X-KITT-Nonce", "")
    signature = request.headers.get("X-KITT-Signature", "")
    raw_body = await request.body()
    try:
        verify_bridge_signature(
            settings.LIVE_BRIDGE_SHARED_SECRET, timestamp, nonce,
            request.method, request.url.path, raw_body, signature,
        )
        consume_bridge_nonce(nonce)
    except BridgeAuthenticationError as error:
        raise HTTPException(status_code=401, detail=str(error))
    from app.live.accounts import get_profile_broker_binding
    binding = get_profile_broker_binding(profile_id)
    if not binding.get("terminal_id"):
        raise HTTPException(status_code=409, detail="An approved MT5 terminal pairing is required.")
    try:
        bridge = record_bridge_quote_tick(profile_id, payload)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error))
    instrument = next(
        (item for item in bridge.get("instruments", []) if item.get("symbol") == payload.symbol),
        {},
    )
    return {
        "status": "accepted",
        "symbol": payload.symbol,
        "tick_time_msc": payload.tick_time_msc,
        "quote_usable": instrument.get("quote_usable") is True,
    }


@router.post("/profiles/{profile_id}/bridge/heartbeat")
async def bridge_heartbeat(profile_id: str, payload: BridgeHeartbeatRequest, request: Request):
    timestamp = request.headers.get("X-KITT-Timestamp", "")
    nonce = request.headers.get("X-KITT-Nonce", "")
    signature = request.headers.get("X-KITT-Signature", "")
    raw_body = await request.body()
    try:
        verify_bridge_signature(settings.LIVE_BRIDGE_SHARED_SECRET, timestamp, nonce, request.method, request.url.path, raw_body, signature)
        consume_bridge_nonce(nonce)
    except BridgeAuthenticationError as error:
        raise HTTPException(status_code=401, detail=str(error))
    # Legacy/manual account rows without an approved terminal pin must re-enter
    # the explicit discovery workflow; a signed heartbeat alone is not approval.
    from app.live.accounts import get_profile_broker_binding
    binding = get_profile_broker_binding(profile_id)
    if not binding.get("terminal_id"):
        raise HTTPException(
            status_code=409,
            detail="MT5 terminal identity has not been paired. Reconnect the EA so authenticated discovery can pair it automatically.",
        )
    try:
        bridge = record_bridge_heartbeat(profile_id, payload)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error))
    market_sessions = []
    for symbol in ("EURUSD", "XAUUSD"):
        try:
            session = get_market_session_from_bridge(symbol, bridge)
            recorded = record_market_session_state(session)
            state = str(session.get("state") or "UNKNOWN").upper()
            if state in {"CLOSED", "DAILY_BREAK", "WEEKEND_CLOSED", "HOLIDAY_CLOSED"}:
                display = {
                    "market_status": "MARKET_CLOSED",
                    "feed_health": "UPDATES_NOT_EXPECTED",
                    "market_updates_expected": False,
                    "treat_stale_quotes_as_market_closed": True,
                }
            elif state == "DISCONNECTED":
                display = {
                    "market_status": "MT5_DISCONNECTED",
                    "feed_health": "CONNECTION_FAILURE",
                    "market_updates_expected": False,
                    "treat_stale_quotes_as_market_closed": False,
                }
            elif state == "UNKNOWN":
                display = {
                    "market_status": "MARKET_STATE_UNKNOWN",
                    "feed_health": "UNVERIFIED",
                    "market_updates_expected": False,
                    "treat_stale_quotes_as_market_closed": False,
                }
            elif state == "PRE_CLOSE":
                display = {
                    "market_status": "MARKET_PRE_CLOSE",
                    "feed_health": "MONITORING",
                    "market_updates_expected": True,
                    "treat_stale_quotes_as_market_closed": False,
                }
            elif state == "REOPENING":
                display = {
                    "market_status": "MARKET_REOPENING",
                    "feed_health": "RECOVERY_PENDING",
                    "market_updates_expected": True,
                    "treat_stale_quotes_as_market_closed": False,
                }
            else:
                display = {
                    "market_status": "MARKET_OPEN",
                    "feed_health": "LIVE_MONITORING",
                    "market_updates_expected": True,
                    "treat_stale_quotes_as_market_closed": False,
                }
            market_sessions.append({**recorded, **display})
        except (ValueError, RuntimeError) as session_error:
            # Session bookkeeping must never reject otherwise valid signed telemetry.
            market_sessions.append({
                "symbol": symbol,
                "status": "SESSION_STATE_UNAVAILABLE",
                "error": str(session_error)[:200],
                "new_positions_allowed": False,
            })
    execution_reconciliation = reconcile_demo_execution_commands(
        profile_id, broker=payload.broker, account_id=payload.account_id,
        server_name=payload.server or "",
        positions=[item.model_dump() for item in payload.positions],
        deals=[item.model_dump() for item in payload.deals],
    )
    try:
        quick_position_reconciliation = reconcile_active_quick_broker_sessions(profile_id)
    except Exception as quick_error:
        quick_position_reconciliation = {
            "status": "blocked", "sessions_considered": 0,
            "sessions_reconciled": 0,
            "blocked_sessions": [{"reason": str(quick_error)[:240]}],
            "order_submission_enabled": False,
        }
    long_reconciliation = None
    history = {
        "connected": False, "deals": [], "deal_count": 0,
        "deal_history_truncated": True,
        "deal_history_audit_truncated": True,
        "deal_history_audit_lookback_hours": 0,
    }
    try:
        history = get_bridge_deal_history(profile_id, limit=10000)
        if broker_deal_history_is_complete(payload, history):
            position_snapshot = get_bridge_status(profile_id)
            long_reconciliation = reconcile_long_position_ledger(
                profile_id, position_snapshot, history["deals"],
                deals_complete=True,
                positions_complete=(
                    payload.authenticated is True
                    and payload.terminal_connected is True
                    and payload.positions_truncated is False
                    and position_snapshot.get("connected") is True
                    and position_snapshot.get("authenticated") is True
                    and position_snapshot.get("account_snapshot_usable") is True
                    and position_snapshot.get("positions_truncated") is False
                ),
            )
        else:
            long_reconciliation = {"status": "blocked", "reason": "Broker deal history is incomplete; Long closure accounting is held open."}
    except ValueError:
        # Missing ownership or ambiguous/incomplete broker evidence must not break telemetry ingestion.
        long_reconciliation = {"status": "blocked", "reason": "Long ownership or broker evidence is not yet reconcilable."}
    candle_sync = sync_mt5_candle_batches(payload.broker, payload.account_id, payload.candle_batches, profile_id=profile_id) if payload.candle_batches else {
        "provider": "mt5_ea", "batch_count": 0, "accepted_batches": 0,
        "rejected_batches": 0, "results": [],
    }
    current_bridge = get_bridge_status(profile_id)
    try:
        protective_stop_audit = audit_protective_stops(
            profile_id, bridge=current_bridge, repair_owned_positions=True,
        )
    except Exception as stop_error:
        protective_stop_audit = {
            "status": "blocked", "complete": False,
            "positions_checked": 0, "protected_count": 0,
            "unprotected_count": 0, "repair_queued_count": 0,
            "blockers": ["PROTECTIVE_STOP_AUDIT_UNAVAILABLE"],
            "reason": str(stop_error)[:240],
            "findings": [], "order_submission_enabled": False,
        }
    try:
        account_risk = evaluate_account_wide_risk(
            profile_id, current_bridge, history,
        )
    except Exception as risk_error:
        account_risk = {
            "status": "blocked",
            "new_positions_allowed": False,
            "blockers": ["ACCOUNT_WIDE_RISK_EVIDENCE_UNAVAILABLE"],
            "reason": str(risk_error)[:240],
            "order_submission_enabled": False,
        }
    account_snapshot_complete = (
        payload.terminal_connected is True
        and payload.authenticated is True
        and current_bridge.get("connected") is True
        and current_bridge.get("authenticated") is True
        and current_bridge.get("account_snapshot_usable") is True
        and current_bridge.get("positions_truncated") is False
        and payload.positions_truncated is False
    )
    execution_status = get_execution_command_reconciliation_status(
        profile_id, broker=payload.broker, account_id=payload.account_id,
        server_name=payload.server or "",
    )
    try:
        long_activation = read_long_trading_activation(profile_id)
        long_activation_known = isinstance(long_activation, dict) and isinstance(long_activation.get("enabled"), bool)
        long_active = long_activation.get("enabled") is True if long_activation_known else None
        long_ownership = get_long_trading_ownership(profile_id)
        # A disabled strategy can still own open positions that require management.
        long_required = bool(long_active) or long_ownership is not None
    except Exception:
        long_activation_known = False
        long_active = None
        long_required = True
    long_ready = (
        long_activation_known
        and (
            not long_required
            or (
                isinstance(long_reconciliation, dict)
                and long_reconciliation.get("ownership_verified") is True
                and long_reconciliation.get("positions_complete") is True
                and long_reconciliation.get("closure_accounting_status") == "complete"
            )
        )
    )
    quick_position_ready = (
        quick_position_reconciliation.get("status") == "complete"
        and quick_position_reconciliation.get("sessions_reconciled")
        == quick_position_reconciliation.get("sessions_considered")
    )
    recovery_states = []
    for symbol in ("EURUSD", "XAUUSD"):
        try:
            instrument = next(
                (item for item in current_bridge.get("instruments", [])
                 if item.get("symbol") == symbol), {},
            )
            candles = get_market_data(
                symbol=symbol, timeframe="M1", limit=1, closed_only=True,
            )
            freshness = (
                market_data_freshness(candles[-1].get("timestamp"), "M1")
                if candles else {"status": "no_data"}
            )
            quotes_fresh = instrument.get("quote_fresh") is True and instrument.get("quote_usable") is True
            candles_fresh = freshness.get("status") == "fresh"
            session = next((item for item in market_sessions if item.get("symbol") == symbol), {})
            market_open = session.get("state") == "OPEN"
            blockers = []
            if not account_snapshot_complete:
                blockers.append("COMPLETE_AUTHENTICATED_POSITION_SNAPSHOT_REQUIRED")
            if current_bridge.get("account_trade_mode") != "DEMO":
                blockers.append("DEMO_ACCOUNT_REQUIRED_FOR_BROKER_ENTRY")
            # No new quote or candle is expected during a confirmed closed
            # session. Freshness becomes a recovery requirement only after
            # MT5 reports the symbol session OPEN again.
            if market_open and not quotes_fresh:
                blockers.append("FRESH_BROKER_QUOTES_REQUIRED")
            if market_open and not candles_fresh:
                blockers.append("FRESH_CLOSED_CANDLES_REQUIRED")
            if execution_status.get("unresolved_count", 0):
                blockers.append("QUICK_LONG_EXECUTION_COMMANDS_UNRESOLVED")
            if account_risk.get("new_positions_allowed") is not True:
                blockers.append("ACCOUNT_WIDE_RISK_GUARD_BLOCKED")
            if protective_stop_audit.get("status") != "clear":
                blockers.append("PROTECTIVE_STOP_AUDIT_NOT_CLEAR")
            owner_requirements = recovery_owner_requirements(
                long_required, quick_position_ready, long_ready,
            )
            if not long_activation_known:
                blockers.append("LONG_ACTIVATION_STATE_UNAVAILABLE")
            if not quick_position_ready:
                blockers.append("QUICK_POSITION_RECONCILIATION_REQUIRED")
            if long_required and not long_ready:
                blockers.append("LONG_POSITION_LEDGER_RECONCILIATION_REQUIRED")
            if not market_open:
                blockers.append("MARKET_SESSION_NOT_OPEN")
            evidence = {
                "checked_at": datetime.now(timezone.utc).isoformat(),
                "bridge_last_seen_at": current_bridge.get("last_seen_at"),
                "broker": current_bridge.get("broker"),
                "account_id": str(current_bridge.get("account_id") or ""),
                "account_trade_mode": current_bridge.get("account_trade_mode"),
                "server": str(current_bridge.get("server") or ""),
                "market_state": session.get("state", "UNKNOWN"),
                "market_reason": session.get("reason", "SESSION_STATE_UNAVAILABLE"),
                "account_snapshot_complete": account_snapshot_complete,
                "quotes_fresh": quotes_fresh,
                "candle_freshness": freshness,
                "candles_fresh": candles_fresh,
                "candles_expected": market_open,
                "quotes_expected": market_open,
                "execution_command_reconciliation": execution_status,
                "account_wide_risk": account_risk,
                "protective_stop_audit": protective_stop_audit,
                "quick_position_reconciliation": quick_position_reconciliation,
                "long_trading_required": long_required,
                **owner_requirements,
                "long_position_reconciliation": long_reconciliation if long_required else {"status": "not_required"},
                "quick_reconciliation_ready": (
                    account_snapshot_complete
                    and quick_position_ready
                    and execution_status.get("unresolved_count", 0) == 0
                ),
                "long_reconciliation_ready": long_ready,
                "resume_ready": not blockers,
                "new_positions_allowed": not blockers,
                "resume_blockers": blockers,
                "order_submission_enabled": False,
            }
            record_market_recovery_evidence(profile_id, symbol, evidence)
            recovery_states.append({"symbol": symbol, **evidence})
        except Exception as recovery_error:
            recovery_states.append({
                "symbol": symbol, "resume_ready": False,
                "new_positions_allowed": False,
                "resume_blockers": ["RECOVERY_EVIDENCE_UNAVAILABLE"],
                "error": str(recovery_error)[:200],
                "order_submission_enabled": False,
            })
    return {"status": "accepted", "bridge": bridge, "market_sync": candle_sync,
            "market_sessions": market_sessions,
            "execution_reconciliation": execution_reconciliation,
            "execution_reconciliation_status": execution_status,
            "account_wide_risk": account_risk,
            "protective_stop_audit": protective_stop_audit,
            "quick_position_reconciliation": quick_position_reconciliation,
            "long_position_reconciliation": long_reconciliation,
            "market_recovery": recovery_states,
            "order_submission_enabled": False,
            "message": "Signed bridge telemetry accepted. Quick and Long recovery evidence is persisted separately; this endpoint cannot submit or authorize LIVE orders."}




async def _authenticate_signal_request(profile_id: str, request: Request) -> None:
    timestamp = request.headers.get("X-KITT-Timestamp", "")
    nonce = request.headers.get("X-KITT-Nonce", "")
    signature = request.headers.get("X-KITT-Signature", "")
    raw_body = await request.body()
    try:
        verify_bridge_signature(
            settings.LIVE_BRIDGE_SHARED_SECRET, timestamp, nonce,
            request.method, request.url.path, raw_body, signature,
        )
        consume_bridge_nonce(nonce)
    except BridgeAuthenticationError as error:
        raise HTTPException(status_code=401, detail=str(error)) from error


def _require_authenticated_profile_terminal(profile_id: str, terminal_id: str):
    binding = get_profile_broker(profile_id)
    bridge = get_bridge_status(profile_id)
    if (
        not binding.get("broker") or not binding.get("account_id")
        or not binding.get("terminal_id")
        or str(terminal_id or "") != str(binding.get("terminal_id") or "")
        or str(bridge.get("terminal_id") or "") != str(terminal_id or "")
        or bridge.get("connected") is not True
        or bridge.get("authenticated") is not True
        or bridge.get("broker") != binding.get("broker")
        or str(bridge.get("account_id") or "") != str(binding.get("account_id") or "")
        or str(bridge.get("server") or "").casefold() != str(binding.get("server_name") or "").casefold()
        or str(bridge.get("account_trade_mode") or "").upper()
           != str(binding.get("account_trade_mode") or "").upper()
    ):
        raise HTTPException(
            status_code=409,
            detail="A fresh authenticated MT5 terminal matching this profile's pinned account and terminal is required.",
        )
    return binding, bridge


@router.post("/profiles/{profile_id}/bridge/signals/poll")
async def poll_bridge_signals(
    profile_id: str, payload: SignalPollRequest, request: Request
):
    await _authenticate_signal_request(profile_id, request)
    _require_authenticated_profile_terminal(profile_id, payload.terminal_id)
    try:
        return poll_signals(profile_id, limit=payload.limit)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/profiles/{profile_id}/bridge/signals/ack")
async def acknowledge_bridge_signal(
    profile_id: str, payload: SignalAcknowledgementRequest, request: Request
):
    await _authenticate_signal_request(profile_id, request)
    _require_authenticated_profile_terminal(profile_id, payload.terminal_id)
    try:
        result = acknowledge_signal(
            profile_id, payload.signal_id,
            outcome=payload.outcome, reason=payload.reason,
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        "status": "accepted",
        **result,
        "order_submission_enabled": False,
    }


@router.post("/profiles/{profile_id}/bridge/positions/manage")
async def manage_demo_position(profile_id: str, payload: PositionManagementRequest, request: Request):
    """Queue a guarded stop modification or partial/full close for a KITT-managed Demo or Live position."""
    await _authenticate_signal_request(profile_id, request)
    try:
        result = queue_demo_position_management(
            profile_id, action=payload.action, position_ticket=payload.position_ticket,
            stop_loss=payload.stop_loss, take_profit=payload.take_profit,
            close_volume=payload.close_volume,
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"status": "accepted", **result, "demo_only": get_bridge_status(profile_id).get("account_trade_mode") == "DEMO",
            "live_quick_execution_armed": read_live_quick_execution_permission(profile_id).get("armed") is True}


@router.post("/profiles/{profile_id}/bridge/execution/poll")
async def poll_demo_execution(profile_id: str, payload: ExecutionCommandPollRequest, request: Request):
    """Deliver idempotent, risk-sized commands to a matching Demo or separately armed Live Quick/Long terminal."""
    await _authenticate_signal_request(profile_id, request)
    try:
        result = poll_demo_execution_commands(profile_id, terminal_id=payload.terminal_id, limit=payload.limit)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        **result,
        "command_delivery_enabled": True,
        "demo_order_submission_enabled": result.get("demo_order_submission_enabled", False),
        "live_order_submission_enabled": result.get("live_order_submission_enabled", False),
        "live_quick_order_submission_enabled": result.get("live_quick_order_submission_enabled", False),
        "live_long_order_submission_enabled": result.get("live_long_order_submission_enabled", False),
    }


@router.post("/profiles/{profile_id}/bridge/execution/ack")
async def acknowledge_demo_execution(
    profile_id: str, payload: ExecutionCommandAcknowledgementRequest, request: Request
):
    await _authenticate_signal_request(profile_id, request)
    try:
        result = acknowledge_demo_execution_command(
            profile_id, payload.command_id, terminal_id=payload.terminal_id, outcome=payload.outcome,
            terminal_ticket=payload.terminal_ticket, fill_price=payload.fill_price,
            filled_volume=payload.filled_volume, retcode=payload.retcode,
            reason=payload.reason,
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        "status": "accepted",
        **result,
        "command_delivery_enabled": True,
        "demo_order_submission_enabled": get_bridge_status(profile_id).get("account_trade_mode") == "DEMO",
        "live_order_submission_enabled": (
            get_bridge_status(profile_id).get("account_trade_mode") == "REAL"
            and (
                read_live_quick_execution_permission(profile_id).get("armed") is True
                or read_live_long_execution_permission(profile_id).get("armed") is True
            )
        ),
        "live_quick_order_submission_enabled": (
            get_bridge_status(profile_id).get("account_trade_mode") == "REAL"
            and read_live_quick_execution_permission(profile_id).get("armed") is True
        ),
        "live_long_order_submission_enabled": (
            get_bridge_status(profile_id).get("account_trade_mode") == "REAL"
            and read_live_long_execution_permission(profile_id).get("armed") is True
        ),
    }


@router.post("/profiles/{profile_id}/preflight/order")
def preflight_live_order(profile_id: str, payload: LiveOrderPreflightRequest):
    """Validate a proposed order against fresh broker telemetry; never submit it."""
    binding = get_profile_broker(profile_id)
    if not binding.get("broker") or not binding.get("account_id") or not binding.get("server_name"):
        raise HTTPException(status_code=409, detail="A complete broker account and MT5 server binding is required.")
    bridge = get_bridge_status(profile_id)
    if bridge.get("connected") is not True or bridge.get("authenticated") is not True:
        raise HTTPException(status_code=409, detail="Fresh authenticated MT5 bridge telemetry is required.")
    if (
        bridge.get("broker") != binding["broker"]
        or str(bridge.get("account_id") or "") != str(binding["account_id"])
        or str(bridge.get("server") or "").casefold() != str(binding["server_name"]).casefold()
    ):
        raise HTTPException(status_code=409, detail="Bridge identity does not match the selected broker account.")
    instrument = next(
        (item for item in bridge.get("instruments", []) if item.get("symbol") == payload.symbol),
        None,
    )
    if instrument is None or instrument.get("quote_usable") is not True:
        raise HTTPException(status_code=409, detail="A fresh usable quote for the selected instrument is required.")
    order = BrokerOrderRequest(
        client_order_id="kitt-preflight-only",
        symbol=payload.symbol,
        side=payload.side,
        quantity=payload.quantity,
        stop_loss=payload.stop_loss,
        take_profit=payload.take_profit,
    )
    try:
        validation = validate_live_order_against_market(order, instrument)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {
        "status": "preflight_passed",
        "profile_id": profile_id,
        "broker": binding["broker"],
        "account_id": binding["account_id"],
        "validation": validation,
        "execution_ready": False,
        "order_submission_enabled": False,
        "position_closure_enabled": False,
        "message": "Market and broker contract checks passed only. This endpoint does not submit, reserve, modify or close an order.",
    }


@router.post("/orders")
def submit_live_order():
    raise HTTPException(status_code=503, detail={
        "code": "LIVE_BROKER_NOT_READY",
        "message": "LIVE order submission is disabled until broker adapters, authenticated account verification, live risk gates and reconciliation are implemented and verified."})

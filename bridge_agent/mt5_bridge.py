"""Read-only MT5 telemetry agent for KITT.

This agent never submits, modifies, or closes an order. It reports the currently
logged-in terminal/account identity and health to KITT using signed heartbeats.
Run only on a trusted Windows machine with the MetaTrader 5 desktop terminal.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

import MetaTrader5 as mt5

from time_utils import normalize_mt5_epoch


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Required environment variable is missing: {name}")
    return value


def _signature(secret: str, timestamp: str, nonce: str, method: str, path: str, body: bytes) -> str:
    import hashlib
    import hmac

    canonical = (
        timestamp.encode("ascii") + b"\n"
        + nonce.encode("ascii") + b"\n"
        + method.upper().encode("ascii") + b"\n"
        + path.encode("utf-8") + b"\n" + body
    )
    return hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()


def _validate_api_url(base_url: str) -> None:
    parsed = urllib.parse.urlparse(base_url)
    if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1"}:
        raise RuntimeError("KITT_API_URL must use HTTPS (HTTP is allowed only for localhost).")
    if parsed.scheme not in {"https", "http"} or not parsed.netloc:
        raise RuntimeError("KITT_API_URL must be an absolute HTTP(S) URL.")


def _margin_per_lot(action: int, broker_symbol: str, volume: float, price: float) -> float | None:
    try:
        calculated = mt5.order_calc_margin(action, broker_symbol, volume, price)
        if calculated is None:
            return None
        amount = float(calculated)
        if not math.isfinite(amount) or amount <= 0 or volume <= 0:
            return None
        return amount / volume
    except Exception:
        return None


def _instrument_snapshot(canonical_symbol: str, broker_symbol: str, server_utc_offset_hours: float = 0.0) -> dict[str, Any] | None:
    if not mt5.symbol_select(broker_symbol, True):
        return None
    info = mt5.symbol_info(broker_symbol)
    tick = mt5.symbol_info_tick(broker_symbol)
    if info is None or tick is None:
        return None
    required = (
        tick.bid, tick.ask, info.point, info.trade_tick_size,
        info.trade_tick_value, info.volume_min, info.volume_max, info.volume_step,
    )
    if not all(value is not None and float(value) > 0 for value in required):
        return None
    if float(tick.ask) < float(tick.bid) or int(tick.time_msc) <= 0:
        return None
    volume_min = float(info.volume_min)
    volume_max = float(info.volume_max)
    reference_volume = min(max(1.0, volume_min), volume_max)
    margin_per_lot_buy = _margin_per_lot(
        mt5.ORDER_TYPE_BUY, broker_symbol, reference_volume, float(tick.ask)
    )
    margin_per_lot_sell = _margin_per_lot(
        mt5.ORDER_TYPE_SELL, broker_symbol, reference_volume, float(tick.bid)
    )
    tick_value_profit = getattr(info, "trade_tick_value_profit", None)
    tick_value_loss = getattr(info, "trade_tick_value_loss", None)
    contract_size = getattr(info, "trade_contract_size", None)

    return {
        "symbol": canonical_symbol,
        "broker_symbol": broker_symbol,
        "bid": float(tick.bid),
        "ask": float(tick.ask),
        "tick_time_msc": normalize_mt5_epoch(int(tick.time_msc), server_utc_offset_hours, milliseconds=True),
        "digits": int(info.digits),
        "point": float(info.point),
        "trade_tick_size": float(info.trade_tick_size),
        "trade_tick_value": float(info.trade_tick_value),
        "trade_tick_value_profit": float(tick_value_profit) if tick_value_profit and float(tick_value_profit) > 0 else None,
        "trade_tick_value_loss": float(tick_value_loss) if tick_value_loss and float(tick_value_loss) > 0 else None,
        "contract_size": float(contract_size) if contract_size and float(contract_size) > 0 else None,
        "margin_per_lot_buy": margin_per_lot_buy,
        "margin_per_lot_sell": margin_per_lot_sell,
        "currency_profit": getattr(info, "currency_profit", None) or None,
        "currency_margin": getattr(info, "currency_margin", None) or None,
        "volume_min": volume_min,
        "volume_max": volume_max,
        "volume_step": float(info.volume_step),
        "trade_mode": int(info.trade_mode),
        "visible": bool(info.visible),
    }


TIMEFRAME_MAP = {
    "M1": mt5.TIMEFRAME_M1,
    "M5": mt5.TIMEFRAME_M5,
    "M15": mt5.TIMEFRAME_M15,
    "M30": mt5.TIMEFRAME_M30,
    "H1": mt5.TIMEFRAME_H1,
    "H4": mt5.TIMEFRAME_H4,
    "D1": mt5.TIMEFRAME_D1,
    "W1": mt5.TIMEFRAME_W1,
}


def _candle_batch(canonical_symbol: str, broker_symbol: str, timeframe: str, limit: int, server_utc_offset_hours: float = 0.0) -> dict[str, Any] | None:
    rates = mt5.copy_rates_from_pos(broker_symbol, TIMEFRAME_MAP[timeframe], 1, limit)
    if rates is None or len(rates) < 30:
        return None
    candles = []
    for rate in rates:
        candles.append({
            "timestamp": normalize_mt5_epoch(int(rate["time"]), server_utc_offset_hours),
            "open": float(rate["open"]),
            "high": float(rate["high"]),
            "low": float(rate["low"]),
            "close": float(rate["close"]),
            "volume": float(rate["tick_volume"]),
        })
    return {"symbol": canonical_symbol, "timeframe": timeframe, "candles": candles}


SUPPORTED_SYMBOLS = {"EURUSD", "XAUUSD"}


def _position_snapshots(server_utc_offset_hours: float = 0.0) -> list[dict[str, Any]]:
    """Return current supported-symbol positions; None from MT5 is an error, not flat."""
    positions = mt5.positions_get()
    if positions is None:
        raise RuntimeError(f"MT5 open-position snapshot unavailable: {mt5.last_error()}")
    snapshots: list[dict[str, Any]] = []
    for position in positions:
        symbol = str(getattr(position, "symbol", "") or "")
        if symbol not in SUPPORTED_SYMBOLS:
            continue
        position_type = int(getattr(position, "type", -1))
        if position_type == mt5.POSITION_TYPE_BUY:
            direction = "BUY"
        elif position_type == mt5.POSITION_TYPE_SELL:
            direction = "SELL"
        else:
            continue
        ticket = int(getattr(position, "ticket", 0) or 0)
        identifier = int(getattr(position, "identifier", 0) or 0)
        opened_msc = int(getattr(position, "time_msc", 0) or 0)
        if opened_msc <= 0:
            opened_msc = int(getattr(position, "time", 0) or 0) * 1000
        volume = float(getattr(position, "volume", 0.0))
        price_open = float(getattr(position, "price_open", 0.0))
        price_current = float(getattr(position, "price_current", 0.0))
        profit = float(getattr(position, "profit", 0.0))
        swap = float(getattr(position, "swap", 0.0))
        if ticket <= 0 or identifier <= 0 or opened_msc <= 0 or not all(
            math.isfinite(value) for value in (volume, price_open, price_current, profit, swap)
        ) or volume <= 0 or price_open <= 0 or price_current <= 0:
            raise RuntimeError("MT5 returned an invalid supported-symbol open position.")
        snapshots.append({
            "ticket": str(ticket),
            "position_id": str(identifier),
            "symbol": symbol,
            "direction": direction,
            "volume": volume,
            "price_open": price_open,
            "price_current": price_current,
            "profit": profit,
            "swap": swap,
            "stop_loss": float(getattr(position, "sl", 0.0)) or None,
            "take_profit": float(getattr(position, "tp", 0.0)) or None,
            "magic": int(getattr(position, "magic", 0) or 0),
            "comment": str(getattr(position, "comment", "") or "")[:128],
            "opened_at_msc": normalize_mt5_epoch(
                opened_msc, server_utc_offset_hours, milliseconds=True
            ),
        })
    if len(snapshots) > 500:
        raise RuntimeError("MT5 open-position snapshot exceeds the safe 500-position limit.")
    return snapshots


def _deal_history_snapshot(
    server_utc_offset_hours: float = 0.0, *, lookback_hours: int = 2
) -> tuple[list[dict[str, Any]], bool]:
    """Return recent supported-symbol trade deals and an explicit completeness flag."""
    if isinstance(lookback_hours, bool) or not isinstance(lookback_hours, int) or not 1 <= lookback_hours <= 24:
        raise ValueError("Deal history lookback must be between 1 and 24 hours.")
    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=lookback_hours)
    history = mt5.history_deals_get(start, end)
    if history is None:
        raise RuntimeError(f"MT5 deal history unavailable: {mt5.last_error()}")
    truncated = len(history) > 500
    selected = history[-500:] if truncated else history
    entry_names = {
        mt5.DEAL_ENTRY_IN: "IN",
        mt5.DEAL_ENTRY_OUT: "OUT",
        mt5.DEAL_ENTRY_INOUT: "INOUT",
        mt5.DEAL_ENTRY_OUT_BY: "OUT_BY",
    }
    deals: list[dict[str, Any]] = []
    for deal in selected:
        symbol = str(getattr(deal, "symbol", "") or "")
        if symbol not in SUPPORTED_SYMBOLS:
            continue
        deal_type = int(getattr(deal, "type", -1))
        if deal_type == mt5.DEAL_TYPE_BUY:
            direction = "BUY"
        elif deal_type == mt5.DEAL_TYPE_SELL:
            direction = "SELL"
        else:
            continue
        entry = entry_names.get(int(getattr(deal, "entry", -1)))
        if entry is None:
            continue
        ticket = int(getattr(deal, "ticket", 0) or 0)
        position_id = int(getattr(deal, "position_id", 0) or 0)
        time_msc = int(getattr(deal, "time_msc", 0) or 0)
        volume = float(getattr(deal, "volume", 0.0))
        price = float(getattr(deal, "price", 0.0))
        profit = float(getattr(deal, "profit", 0.0))
        commission = float(getattr(deal, "commission", 0.0))
        swap = float(getattr(deal, "swap", 0.0))
        fee = float(getattr(deal, "fee", 0.0))
        if ticket <= 0 or position_id <= 0 or time_msc <= 0 or not all(
            math.isfinite(value) for value in (volume, price, profit, commission, swap, fee)
        ) or volume <= 0 or price <= 0:
            truncated = True
            continue
        deals.append({
            "ticket": str(ticket),
            "position_id": str(position_id),
            "symbol": symbol,
            "direction": direction,
            "entry": entry,
            "volume": volume,
            "price": price,
            "profit": profit,
            "commission": commission,
            "swap": swap,
            "fee": fee,
            "magic": int(getattr(deal, "magic", 0) or 0),
            "comment": str(getattr(deal, "comment", "") or "")[:128],
            "time_msc": normalize_mt5_epoch(
                time_msc, server_utc_offset_hours, milliseconds=True
            ),
        })
    return deals, truncated


def _account_trade_mode(account: Any) -> str:
    """Map MT5 ACCOUNT_TRADE_MODE_* to a verified KITT account mode."""
    raw_mode = getattr(account, "trade_mode", None)
    if isinstance(raw_mode, bool):
        return "UNKNOWN"
    try:
        mode = int(raw_mode)
    except (TypeError, ValueError, OverflowError):
        return "UNKNOWN"
    mode_map = {
        int(getattr(mt5, "ACCOUNT_TRADE_MODE_DEMO", 0)): "DEMO",
        int(getattr(mt5, "ACCOUNT_TRADE_MODE_CONTEST", 1)): "CONTEST",
        int(getattr(mt5, "ACCOUNT_TRADE_MODE_REAL", 2)): "REAL",
    }
    return mode_map.get(mode, "UNKNOWN")


def _account_payload(expected_broker: str, expected_account: str, expected_server: str, *, include_candles: bool = False, candle_limit: int = 300, server_utc_offset_hours: float = 0.0) -> dict[str, Any]:
    terminal = mt5.terminal_info()
    account = mt5.account_info()
    terminal_connected = bool(terminal and getattr(terminal, "connected", False))
    actual_login = str(account.login) if account is not None else ""
    actual_server = str(account.server).strip() if account is not None else ""
    identity_matches = (
        account is not None
        and actual_login == expected_account
        and actual_server.casefold() == expected_server.casefold()
        and terminal_connected
    )
    instruments: list[dict[str, Any]] = []
    instrument_errors: dict[str, str] = {}
    candle_batches: list[dict[str, Any]] = []
    candle_errors: dict[str, str] = {}
    positions: list[dict[str, Any]] = []
    deals: list[dict[str, Any]] = []
    deal_history_truncated = False
    if identity_matches:
        positions = _position_snapshots(server_utc_offset_hours)
        deals, deal_history_truncated = _deal_history_snapshot(
            server_utc_offset_hours,
            lookback_hours=max(1, min(int(os.getenv("KITT_DEAL_HISTORY_LOOKBACK_HOURS", "2")), 24)),
        )
        symbol_map = {
            "EURUSD": os.getenv("KITT_SYMBOL_EURUSD", "EURUSD").strip(),
            "XAUUSD": os.getenv("KITT_SYMBOL_XAUUSD", "XAUUSD").strip(),
        }
        for canonical, broker_symbol in symbol_map.items():
            if not broker_symbol:
                instrument_errors[canonical] = "No broker symbol mapping configured."
                continue
            snapshot = _instrument_snapshot(canonical, broker_symbol, server_utc_offset_hours)
            if snapshot is None:
                instrument_errors[canonical] = (
                    f"Symbol '{broker_symbol}' is unavailable or has incomplete quote/specification data."
                )
            else:
                instruments.append(snapshot)
            if include_candles and broker_symbol:
                for timeframe in TIMEFRAME_MAP:
                    try:
                        batch = _candle_batch(canonical, broker_symbol, timeframe, candle_limit, server_utc_offset_hours)
                        if batch is None:
                            candle_errors[f"{canonical}:{timeframe}"] = "MT5 returned fewer than 30 historical candles."
                        else:
                            candle_batches.append(batch)
                    except Exception as error:
                        candle_errors[f"{canonical}:{timeframe}"] = str(error)[:200]
    return {
        "broker": expected_broker,
        "account_id": expected_account,
        "terminal_connected": terminal_connected,
        "authenticated": bool(identity_matches),
        "trading_allowed": bool(
            identity_matches
            and getattr(account, "trade_allowed", False)
            and getattr(account, "trade_expert", False)
        ),
        "account_trade_mode": _account_trade_mode(account) if identity_matches else "UNKNOWN",
        "account_currency": str(account.currency) if identity_matches else None,
        "balance": float(account.balance) if identity_matches else None,
        "equity": float(account.equity) if identity_matches else None,
        "used_margin": float(account.margin) if identity_matches else None,
        "free_margin": float(account.margin_free) if identity_matches else None,
        "leverage": int(account.leverage) if identity_matches else None,
        "server": actual_server or None,
        "platform": "MT5",
        "instruments": instruments,
        "instrument_errors": instrument_errors,
        "candle_batches": candle_batches,
        "candle_errors": candle_errors,
        "positions": positions,
        "deals": deals,
        "deal_history_truncated": deal_history_truncated,
    }


def send_heartbeat(
    api_url: str,
    profile_id: str,
    secret: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    path = f"/live-api/profiles/{urllib.parse.quote(profile_id, safe='')}/bridge/heartbeat"
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True, allow_nan=False).encode("utf-8")
    timestamp = str(int(time.time()))
    nonce = secrets.token_urlsafe(24)
    signature = _signature(secret, timestamp, nonce, "POST", path, body)
    request = urllib.request.Request(
        api_url.rstrip("/") + path,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-KITT-Timestamp": timestamp,
            "X-KITT-Nonce": nonce,
            "X-KITT-Signature": signature,
        },
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description="KITT read-only MetaTrader 5 bridge")
    parser.add_argument("--once", action="store_true", help="send one heartbeat and exit")
    args = parser.parse_args()

    api_url = _required("KITT_API_URL").rstrip("/")
    profile_id = _required("KITT_PROFILE_ID")
    secret = _required("KITT_BRIDGE_SHARED_SECRET")
    broker = _required("KITT_BROKER").upper()
    account_id = _required("KITT_ACCOUNT_ID")
    server = _required("KITT_SERVER_NAME")
    server_utc_offset_hours = float(os.getenv("KITT_MT5_SERVER_UTC_OFFSET_HOURS", "0"))
    # Validate the configured offset before connecting to MT5.
    normalize_mt5_epoch(1, server_utc_offset_hours)
    candle_limit = max(30, min(int(os.getenv("KITT_CANDLE_HISTORY_BARS", "300")), 500))
    candle_sync_interval = max(30, min(int(os.getenv("KITT_CANDLE_SYNC_INTERVAL_SECONDS", "60")), 3600))
    last_candle_sync = 0.0
    terminal_path = os.getenv("MT5_TERMINAL_PATH", "").strip()
    if len(secret) < 32:
        raise RuntimeError("KITT_BRIDGE_SHARED_SECRET must contain at least 32 characters.")
    if broker not in {"EXNESS", "HEADWAY"}:
        raise RuntimeError("KITT_BROKER must be EXNESS or HEADWAY.")
    _validate_api_url(api_url)

    initialized = mt5.initialize(path=terminal_path) if terminal_path else mt5.initialize()
    if not initialized:
        print(f"MT5 terminal initialization failed: {mt5.last_error()}")
    else:
        print("MT5 terminal initialized; read-only telemetry mode active.")

    try:
        while True:
            if not initialized:
                initialized = mt5.initialize(path=terminal_path) if terminal_path else mt5.initialize()
            now = time.monotonic()
            include_candles = now - last_candle_sync >= candle_sync_interval
            payload = _account_payload(broker, account_id, server, include_candles=include_candles, candle_limit=candle_limit, server_utc_offset_hours=server_utc_offset_hours) if initialized else {
                "broker": broker,
                "account_id": account_id,
                "terminal_connected": False,
                "authenticated": False,
                "trading_allowed": False,
                "platform": "MT5",
            }
            try:
                result = send_heartbeat(api_url, profile_id, secret, payload)
                if initialized and include_candles:
                    last_candle_sync = now
                bridge = result.get("bridge", {})
                state = bridge.get("status", "UNKNOWN")
                print(f"{datetime.now(timezone.utc).isoformat()} bridge={state} "
                      f"authenticated={bridge.get('authenticated', False)} "
                      f"trading_allowed={bridge.get('trading_allowed', False)}")
            except (urllib.error.URLError, TimeoutError, ValueError) as error:
                print(f"Heartbeat delivery failed: {error}")

            if args.once:
                break
            time.sleep(15)
    finally:
        if initialized:
            mt5.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

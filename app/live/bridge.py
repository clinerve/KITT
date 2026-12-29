"""Authenticated heartbeat boundary for a local broker execution bridge."""
from __future__ import annotations
import hashlib
import hmac
import json
import math
import re
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any
from app.db.database import get_connection
from app.live.accounts import get_profile_broker_binding as get_profile_broker

NONCE_PATTERN = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
MAX_CLOCK_SKEW_SECONDS = 60
HEARTBEAT_TTL_SECONDS = 90
MAX_QUOTE_AGE_SECONDS = 30
SUPPORTED_MARKET_SYMBOLS = frozenset({"EURUSD", "XAUUSD"})

class BridgeAuthenticationError(RuntimeError):
    """Raised when a bridge request cannot be authenticated safely."""

def canonical_bridge_message(timestamp: str, nonce: str, method: str, path: str, body: bytes) -> bytes:
    return (timestamp.encode("ascii") + b"\n" + nonce.encode("ascii") + b"\n" + method.upper().encode("ascii") + b"\n" + path.encode("utf-8") + b"\n" + body)

def sign_bridge_message(secret: str, timestamp: str, nonce: str, method: str, path: str, body: bytes) -> str:
    if not secret or len(secret) < 32:
        raise BridgeAuthenticationError("Bridge shared secret must be at least 32 characters.")
    return hmac.new(secret.encode("utf-8"), canonical_bridge_message(timestamp, nonce, method, path, body), hashlib.sha256).hexdigest()

def verify_bridge_signature(secret: str, timestamp: str, nonce: str, method: str, path: str, body: bytes, signature: str, *, now: float | None = None) -> None:
    if not secret or len(secret) < 32:
        raise BridgeAuthenticationError("LIVE bridge authentication is not configured.")
    if not timestamp.isdigit() or not NONCE_PATTERN.fullmatch(nonce or ""):
        raise BridgeAuthenticationError("Bridge timestamp or nonce is malformed.")
    current_time = time.time() if now is None else now
    if abs(current_time - int(timestamp)) > MAX_CLOCK_SKEW_SECONDS:
        raise BridgeAuthenticationError("Bridge request timestamp is outside the allowed clock window.")
    expected = sign_bridge_message(secret, timestamp, nonce, method, path, body)
    if not hmac.compare_digest(expected, (signature or "").lower()):
        raise BridgeAuthenticationError("Bridge request signature is invalid.")

def consume_bridge_nonce(nonce: str) -> None:
    try:
        with get_connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS live_bridge_nonces (
                nonce TEXT PRIMARY KEY, created_at TEXT NOT NULL)""")
            db.execute("DELETE FROM live_bridge_nonces WHERE julianday(created_at) < julianday('now', '-10 minutes')")
            db.execute("INSERT INTO live_bridge_nonces (nonce, created_at) VALUES (?, ?)",
                       (nonce, datetime.now(timezone.utc).isoformat()))
    except sqlite3.IntegrityError as error:
        raise BridgeAuthenticationError("Bridge nonce has already been used.") from error

def initialise_live_bridge_schema() -> None:
    with get_connection() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS live_bridge_heartbeats (
            profile_id TEXT PRIMARY KEY,
            broker TEXT NOT NULL CHECK (broker IN ('EXNESS', 'HEADWAY')),
            account_id TEXT NOT NULL,
            terminal_id TEXT NOT NULL DEFAULT '',
            terminal_connected INTEGER NOT NULL,
            authenticated INTEGER NOT NULL,
            trading_allowed INTEGER NOT NULL,
            account_currency TEXT,
            balance REAL,
            equity REAL,
            leverage INTEGER,
            used_margin REAL,
            free_margin REAL,
            account_trade_mode TEXT NOT NULL DEFAULT 'UNKNOWN',
            server TEXT,
            platform TEXT NOT NULL DEFAULT 'MT5',
            last_seen_at TEXT NOT NULL,
            instruments_json TEXT NOT NULL DEFAULT '{}')""")
        columns = {row["name"] for row in db.execute("PRAGMA table_info(live_bridge_heartbeats)").fetchall()}
        if "terminal_id" not in columns:
            db.execute("ALTER TABLE live_bridge_heartbeats ADD COLUMN terminal_id TEXT NOT NULL DEFAULT ''")
        if "instruments_json" not in columns:
            db.execute("ALTER TABLE live_bridge_heartbeats ADD COLUMN instruments_json TEXT NOT NULL DEFAULT '{}'")
        for column, sql_type in (
            ("leverage", "INTEGER"),
            ("used_margin", "REAL"),
            ("free_margin", "REAL"),
            ("account_trade_mode", "TEXT NOT NULL DEFAULT 'UNKNOWN'"),
        ):
            if column not in columns:
                db.execute(f"ALTER TABLE live_bridge_heartbeats ADD COLUMN {column} {sql_type}")
        db.execute("""CREATE TABLE IF NOT EXISTS live_bridge_quote_ticks (
            profile_id TEXT NOT NULL,
            symbol TEXT NOT NULL CHECK(symbol IN ('EURUSD','XAUUSD')),
            broker TEXT NOT NULL,
            account_id TEXT NOT NULL,
            server_name TEXT NOT NULL,
            terminal_id TEXT NOT NULL,
            bid REAL NOT NULL,
            ask REAL NOT NULL,
            tick_time_msc INTEGER NOT NULL,
            m1_candle_time_msc INTEGER,
            m1_open REAL,
            m1_high REAL,
            m1_low REAL,
            m1_close REAL,
            received_at TEXT NOT NULL,
            PRIMARY KEY(profile_id, symbol))""")
        quote_columns = {
            row["name"] for row in db.execute("PRAGMA table_info(live_bridge_quote_ticks)").fetchall()
        }
        for column, sql_type in (
            ("m1_candle_time_msc", "INTEGER"),
            ("m1_open", "REAL"), ("m1_high", "REAL"),
            ("m1_low", "REAL"), ("m1_close", "REAL"),
        ):
            if column not in quote_columns:
                db.execute(f"ALTER TABLE live_bridge_quote_ticks ADD COLUMN {column} {sql_type}")
        db.execute("""CREATE TABLE IF NOT EXISTS live_bridge_nonces (
            nonce TEXT PRIMARY KEY, created_at TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS live_bridge_deals (
            profile_id TEXT NOT NULL,
            broker TEXT NOT NULL,
            account_id TEXT NOT NULL,
            server_name TEXT NOT NULL DEFAULT '',
            ticket TEXT NOT NULL,
            position_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            time_msc INTEGER NOT NULL,
            payload_json TEXT NOT NULL,
            first_seen_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            PRIMARY KEY (profile_id, broker, account_id, server_name, ticket))""")
        deal_columns = {row["name"] for row in db.execute("PRAGMA table_info(live_bridge_deals)").fetchall()}
        if "server_name" not in deal_columns:
            # Legacy rows have no trustworthy server attribution and remain unassigned.
            db.execute("ALTER TABLE live_bridge_deals ADD COLUMN server_name TEXT")
        deal_pk = [
            row["name"] for row in sorted(
                (row for row in db.execute("PRAGMA table_info(live_bridge_deals)").fetchall()
                 if int(row["pk"] or 0) > 0),
                key=lambda row: int(row["pk"]),
            )
        ]
        expected_deal_pk = ["profile_id", "broker", "account_id", "server_name", "ticket"]
        if deal_pk != expected_deal_pk:
            # Migrate the former (profile_id, ticket) key without discarding history.
            # Legacy rows with unknown server identity are retained under an empty key.
            db.execute("DROP INDEX IF EXISTS idx_live_bridge_deals_profile_server_time")
            db.execute("ALTER TABLE live_bridge_deals RENAME TO live_bridge_deals_legacy")
            db.execute("""CREATE TABLE live_bridge_deals (
                profile_id TEXT NOT NULL,
                broker TEXT NOT NULL,
                account_id TEXT NOT NULL,
                server_name TEXT NOT NULL DEFAULT '',
                ticket TEXT NOT NULL,
                position_id TEXT NOT NULL,
                symbol TEXT NOT NULL,
                time_msc INTEGER NOT NULL,
                payload_json TEXT NOT NULL,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                PRIMARY KEY (profile_id, broker, account_id, server_name, ticket))""")
            db.execute("""INSERT INTO live_bridge_deals (
                profile_id, broker, account_id, server_name, ticket, position_id, symbol,
                time_msc, payload_json, first_seen_at, last_seen_at
            ) SELECT profile_id, broker, account_id, COALESCE(server_name, ''), ticket,
                     position_id, symbol, time_msc, payload_json, first_seen_at, last_seen_at
              FROM live_bridge_deals_legacy""")
            db.execute("DROP TABLE live_bridge_deals_legacy")
        db.execute("""CREATE INDEX IF NOT EXISTS idx_live_bridge_deals_profile_server_time
            ON live_bridge_deals(profile_id, broker, account_id, server_name, time_msc DESC)""")

def _invalidate_profile_heartbeat(profile_id: str) -> None:
    """Immediately make a previously connected snapshot unusable after identity drift."""
    with get_connection() as db:
        db.execute(
            """UPDATE live_bridge_heartbeats
               SET terminal_connected=0, authenticated=0, trading_allowed=0,
                   last_seen_at=?
               WHERE profile_id=?""",
            (datetime.now(timezone.utc).isoformat(), profile_id),
        )


def record_bridge_heartbeat(profile_id: str, payload: Any) -> dict[str, Any]:
    binding = get_profile_broker(profile_id)
    if not binding.get("broker") or not binding.get("account_id"):
        raise ValueError("Select one broker account for this profile before pairing a bridge.")
    if payload.broker != binding["broker"] or payload.account_id != binding["account_id"]:
        _invalidate_profile_heartbeat(profile_id)
        raise ValueError("Bridge broker/account identity does not match this profile's selected account.")
    observed_server = str(payload.server or "").strip()
    if not observed_server:
        raise ValueError("Bridge must report its exact MT5 server before it can be paired.")
    expected_server = str(binding.get("server_name") or "").strip()
    if expected_server and observed_server.casefold() != expected_server.casefold():
        _invalidate_profile_heartbeat(profile_id)
        raise ValueError("Bridge MT5 server does not match this profile's selected server.")
    expected_terminal = str(binding.get("terminal_id") or "").strip()
    observed_terminal = str(getattr(payload, "terminal_id", "") or "").strip()
    if expected_terminal and observed_terminal != expected_terminal:
        _invalidate_profile_heartbeat(profile_id)
        raise ValueError("Bridge terminal identity does not match the approved MT5 pairing.")
    expected_account_mode = str(binding.get("account_trade_mode") or "").strip().upper()
    observed_account_mode = str(getattr(payload, "account_trade_mode", "UNKNOWN") or "UNKNOWN").strip().upper()
    if expected_account_mode and observed_account_mode != expected_account_mode:
        # A conflicting signed heartbeat invalidates the old profile connection
        # immediately; never leave the previous account appearing connected.
        _invalidate_profile_heartbeat(profile_id)
        raise ValueError(
            "Authenticated MT5 account mode does not match this profile's pinned account type."
        )
    if payload.broker not in {"EXNESS", "HEADWAY"}:
        raise ValueError("Bridge broker must be EXNESS or HEADWAY.")
    for field in ("balance", "equity", "used_margin", "free_margin"):
        value = getattr(payload, field)
        if value is not None and (not math.isfinite(value) or value < 0):
            raise ValueError(f"Bridge {field} must be a finite non-negative number.")
    market_sessions = []
    for item in getattr(payload, "market_sessions", []):
        if item.symbol not in SUPPORTED_MARKET_SYMBOLS:
            raise ValueError("Bridge market-session telemetry may contain only EURUSD and XAUUSD.")
        if not item.broker_symbol or len(item.broker_symbol) > 40 or item.server_time_msc <= 0:
            raise ValueError("Broker market-session identity and server timestamp are required.")
        if item.schedule_known and item.session_open is None:
            raise ValueError("Known broker sessions must explicitly report open or closed.")
        if not item.schedule_known and item.session_open is not None:
            raise ValueError("Unknown broker sessions cannot claim open or closed.")
        market_sessions.append(item.model_dump())
    if len({item["symbol"] for item in market_sessions}) != len(market_sessions):
        raise ValueError("Bridge payload contains duplicate broker market-session symbols.")
    if market_sessions and not (payload.authenticated and payload.terminal_connected):
        raise ValueError("Disconnected or unauthenticated bridge heartbeats cannot report market sessions.")
    instruments = []
    for item in payload.instruments:
        if item.symbol not in SUPPORTED_MARKET_SYMBOLS:
            raise ValueError("Bridge market telemetry may contain only EURUSD and XAUUSD.")
        if not item.broker_symbol or len(item.broker_symbol) > 40:
            raise ValueError("Broker symbol name must contain 1 to 40 characters.")
        numeric_fields = ("bid", "ask", "point", "trade_tick_size", "trade_tick_value",
                          "volume_min", "volume_max", "volume_step")
        for field in numeric_fields:
            value = getattr(item, field)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"Instrument {item.symbol} {field} must be finite and positive.")
        for field in ("trade_tick_value_profit", "trade_tick_value_loss", "contract_size",
                      "margin_per_lot_buy", "margin_per_lot_sell"):
            value = getattr(item, field)
            if value is not None and (not math.isfinite(value) or value <= 0):
                raise ValueError(f"Instrument {item.symbol} {field} must be finite and positive.")
        for field in ("currency_profit", "currency_margin"):
            value = getattr(item, field)
            if value is not None and (len(value) != 3 or not value.isalpha()):
                raise ValueError(f"Instrument {item.symbol} {field} must be a three-letter currency code.")
        if item.ask < item.bid:
            raise ValueError(f"Instrument {item.symbol} ask cannot be below bid.")
        if item.volume_min > item.volume_max or item.volume_step > item.volume_max:
            raise ValueError(f"Instrument {item.symbol} volume constraints are inconsistent.")
        if item.digits < 0 or item.digits > 10 or item.tick_time_msc <= 0:
            raise ValueError(f"Instrument {item.symbol} precision or tick timestamp is invalid.")
        instruments.append(item.model_dump())
    if len({item["symbol"] for item in instruments}) != len(instruments):
        raise ValueError("Bridge payload contains duplicate canonical instruments.")
    positions = []
    for item in payload.positions:
        if item.symbol not in SUPPORTED_MARKET_SYMBOLS:
            raise ValueError("Bridge positions may contain only EURUSD and XAUUSD.")
        if not item.ticket or not item.position_id or item.volume <= 0:
            raise ValueError("Bridge position identity and volume are required.")
        if not all(math.isfinite(value) for value in (
            item.volume, item.price_open, item.price_current, item.profit, item.swap
        )):
            raise ValueError("Bridge position values must be finite.")
        positions.append(item.model_dump())
    if len({item["ticket"] for item in positions}) != len(positions):
        raise ValueError("Bridge payload contains duplicate position tickets.")
    if positions and not (payload.authenticated and payload.terminal_connected):
        raise ValueError("Disconnected or unauthenticated bridge heartbeats cannot report positions.")
    deals_by_ticket = {}
    for item in [*payload.deals, *payload.audit_deals]:
        if item.symbol not in SUPPORTED_MARKET_SYMBOLS:
            raise ValueError("Bridge deal history may contain only EURUSD and XAUUSD.")
        if not item.ticket or not item.position_id or item.volume <= 0:
            raise ValueError("Bridge deal identity and volume are required.")
        if not all(math.isfinite(value) for value in (
            item.volume, item.price, item.profit, item.commission, item.swap, item.fee
        )):
            raise ValueError("Bridge deal values must be finite.")
        deal = item.model_dump()
        existing = deals_by_ticket.get(item.ticket)
        if existing is not None:
            if existing != deal:
                raise ValueError("Forward and audit lanes disagree about the same broker deal.")
            continue
        deals_by_ticket[item.ticket] = deal
    deals = list(deals_by_ticket.values())
    if deals and not (payload.authenticated and payload.terminal_connected):
        raise ValueError("Disconnected or unauthenticated bridge heartbeats cannot report deal history.")
    seen_at = datetime.now(timezone.utc).isoformat()
    with get_connection() as db:
        if not expected_account_mode and observed_account_mode in {"DEMO", "REAL", "CONTEST"}:
            # Legacy bindings without a stored mode are pinned by the first
            # authenticated, fully validated MT5 heartbeat. Later account-mode
            # changes are rejected rather than silently changing profile type.
            db.execute(
                """UPDATE live_broker_profiles SET account_trade_mode=?, updated_at=?
                   WHERE profile_id=? AND broker=? AND account_id=?
                     AND (account_trade_mode IS NULL OR trim(account_trade_mode)='')""",
                (observed_account_mode, seen_at, profile_id, payload.broker, payload.account_id),
            )
            pinned_mode = db.execute(
                "SELECT account_trade_mode FROM live_broker_profiles WHERE profile_id=? AND broker=? AND account_id=?",
                (profile_id, payload.broker, payload.account_id),
            ).fetchone()
            if not pinned_mode or str(pinned_mode["account_trade_mode"] or "").upper() != observed_account_mode:
                raise ValueError("MT5 account mode changed while this profile binding was being established.")
        if not expected_server:
            # Pin the first authenticated broker/account heartbeat only after
            # validating its full payload. Keep the binding update in the same
            # transaction as heartbeat/deal persistence so rejected telemetry
            # cannot reserve a profile's server identity.
            db.execute(
                """UPDATE live_broker_profiles SET server_name=?, updated_at=?
                   WHERE profile_id=? AND broker=? AND account_id=?
                     AND (server_name IS NULL OR trim(server_name)='')""",
                (observed_server, seen_at, profile_id, payload.broker, payload.account_id),
            )
            pinned = db.execute(
                "SELECT server_name FROM live_broker_profiles WHERE profile_id=? AND broker=? AND account_id=?",
                (profile_id, payload.broker, payload.account_id),
            ).fetchone()
            pinned_server = str(pinned["server_name"] or "").strip() if pinned else ""
            if not pinned_server or pinned_server.casefold() != observed_server.casefold():
                raise ValueError("Bridge MT5 server does not match this profile's selected server.")
        db.execute("""INSERT INTO live_bridge_heartbeats (
            profile_id, broker, account_id, terminal_id, terminal_connected, authenticated,
            trading_allowed, account_currency, balance, equity, leverage, used_margin,
            free_margin, account_trade_mode, server, platform, last_seen_at, instruments_json
         ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(profile_id) DO UPDATE SET
            broker=excluded.broker, account_id=excluded.account_id, terminal_id=excluded.terminal_id,
            terminal_connected=excluded.terminal_connected, authenticated=excluded.authenticated,
            trading_allowed=excluded.trading_allowed, account_currency=excluded.account_currency,
            balance=excluded.balance, equity=excluded.equity, leverage=excluded.leverage,
            used_margin=excluded.used_margin, free_margin=excluded.free_margin,
            account_trade_mode=excluded.account_trade_mode,
            server=excluded.server, platform=excluded.platform, last_seen_at=excluded.last_seen_at,
            instruments_json=excluded.instruments_json""",
            (profile_id, payload.broker, payload.account_id, str(getattr(payload, "terminal_id", "") or "")[:128],
             int(payload.terminal_connected), int(payload.authenticated), int(payload.trading_allowed), payload.account_currency,
             payload.balance, payload.equity, payload.leverage, payload.used_margin, payload.free_margin,
             payload.account_trade_mode, payload.server, payload.platform, seen_at,
             json.dumps({"instruments": instruments, "market_sessions": market_sessions,
                         "market_session_telemetry_present": (
                             "market_sessions" in getattr(payload, "model_fields_set", set())
                         ),
                         "errors": payload.instrument_errors, "positions": positions,
                         "positions_snapshot_present": (
                             "positions" in getattr(payload, "model_fields_set", set())
                         ),
                         "positions_truncated": payload.positions_truncated,
                         "deal_history_truncated": payload.deal_history_truncated,
                         "deal_history_audit_truncated": payload.deal_history_audit_truncated,
                         "deal_history_audit_lookback_hours": payload.deal_history_audit_lookback_hours,
                         "account_trade_mode": payload.account_trade_mode,
                         "broker_entry_switch_reported": bool(getattr(payload, "broker_entry_armed", False)),
                         "demo_entry_switch_reported": bool(getattr(payload, "demo_entry_armed", False)),
                         "live_entry_switch_reported": bool(getattr(payload, "live_entry_capable", False)),
                         "live_long_entry_switch_reported": bool(getattr(payload, "live_long_entry_capable", False))},
                        separators=(",", ":"), allow_nan=False)))
        for deal in deals:
            db.execute("""INSERT INTO live_bridge_deals (
                profile_id, broker, account_id, server_name, ticket, position_id, symbol,
                time_msc, payload_json, first_seen_at, last_seen_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(profile_id, broker, account_id, server_name, ticket) DO UPDATE SET
                broker=excluded.broker,
                account_id=excluded.account_id,
                server_name=excluded.server_name,
                position_id=excluded.position_id,
                symbol=excluded.symbol,
                time_msc=excluded.time_msc,
                payload_json=excluded.payload_json,
                last_seen_at=excluded.last_seen_at""",
                (profile_id, payload.broker, payload.account_id, str(payload.server or "").strip(),
                 deal["ticket"], deal["position_id"], deal["symbol"], deal["time_msc"],
                 json.dumps(deal, separators=(",", ":"), allow_nan=False), seen_at, seen_at))
        retention_cutoff = int(time.time() * 1000) - (90 * 24 * 60 * 60 * 1000)
        db.execute("DELETE FROM live_bridge_deals WHERE time_msc < ?", (retention_cutoff,))
    return get_bridge_status(profile_id)

def record_bridge_quote_tick(profile_id: str, payload: Any) -> dict[str, Any]:
    """Persist only newer quote ticks from the already authenticated paired terminal."""
    initialise_live_bridge_schema()
    bridge = get_bridge_status(profile_id)
    binding = get_profile_broker(profile_id)
    if (
        bridge.get("connected") is not True or bridge.get("authenticated") is not True
        or bridge.get("broker") != payload.broker
        or str(bridge.get("account_id") or "") != str(payload.account_id)
        or str(bridge.get("server") or "").casefold() != str(payload.server_name).casefold()
        or str(bridge.get("terminal_id") or "") != str(payload.terminal_id)
        or binding.get("broker") != payload.broker
        or str(binding.get("account_id") or "") != str(payload.account_id)
        or str(binding.get("server_name") or "").casefold() != str(payload.server_name).casefold()
        or str(binding.get("terminal_id") or "") != str(payload.terminal_id)
    ):
        raise ValueError("Quote tick identity does not match the authenticated paired MT5 terminal.")
    instrument = next(
        (item for item in bridge.get("instruments", []) if item.get("symbol") == payload.symbol),
        None,
    )
    if not isinstance(instrument, dict) or instrument.get("broker_symbol") != payload.broker_symbol:
        raise ValueError("Quote tick symbol does not match the paired MT5 instrument.")
    now_ms = int(time.time() * 1000)
    if payload.tick_time_msc > now_ms + MAX_CLOCK_SKEW_SECONDS * 1000:
        raise ValueError("Quote tick timestamp is too far in the future.")
    if payload.tick_time_msc < now_ms - MAX_QUOTE_AGE_SECONDS * 1000:
        raise ValueError("Quote tick is stale and cannot refresh the broker quote.")
    with get_connection() as db:
        db.execute("""
            INSERT INTO live_bridge_quote_ticks (
                profile_id, symbol, broker, account_id, server_name, terminal_id,
                bid, ask, tick_time_msc, m1_candle_time_msc,
                m1_open, m1_high, m1_low, m1_close, received_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(profile_id, symbol) DO UPDATE SET
                broker=excluded.broker, account_id=excluded.account_id,
                server_name=excluded.server_name, terminal_id=excluded.terminal_id,
                bid=excluded.bid, ask=excluded.ask,
                tick_time_msc=excluded.tick_time_msc,
                m1_candle_time_msc=excluded.m1_candle_time_msc,
                m1_open=excluded.m1_open, m1_high=excluded.m1_high,
                m1_low=excluded.m1_low, m1_close=excluded.m1_close,
                received_at=excluded.received_at
            WHERE excluded.tick_time_msc > live_bridge_quote_ticks.tick_time_msc
        """, (
            profile_id, payload.symbol, payload.broker, payload.account_id,
            payload.server_name, payload.terminal_id, payload.bid, payload.ask,
            payload.tick_time_msc, getattr(payload, "m1_candle_time_msc", None),
            getattr(payload, "m1_open", None), getattr(payload, "m1_high", None),
            getattr(payload, "m1_low", None), getattr(payload, "m1_close", None),
            datetime.now(timezone.utc).isoformat(),
        ))
    return get_bridge_status(profile_id)


def get_bridge_status(profile_id: str) -> dict[str, Any]:
    with get_connection() as db:
        row = db.execute("SELECT * FROM live_bridge_heartbeats WHERE profile_id = ?", (profile_id,)).fetchone()
    if row is None:
        return {"profile_id": profile_id, "status": "NOT_PAIRED", "connected": False,
                "authenticated": False, "trading_allowed": False,
                "order_submission_enabled": False,
                "blocked_reason": "No authenticated bridge heartbeat has been received."}
    result = dict(row)
    market_snapshot = json.loads(result.pop("instruments_json", "{}") or "{}")
    result["instruments"] = market_snapshot.get("instruments", [])
    result["market_sessions"] = market_snapshot.get("market_sessions", [])
    result["market_session_telemetry_present"] = bool(
        market_snapshot.get("market_session_telemetry_present", False)
    )
    result["instrument_errors"] = market_snapshot.get("errors", {})
    result["positions"] = market_snapshot.get("positions", [])
    result["positions_snapshot_present"] = bool(market_snapshot.get("positions_snapshot_present", False))
    result["positions_truncated"] = bool(market_snapshot.get("positions_truncated", True))
    result["deal_history_truncated"] = bool(market_snapshot.get("deal_history_truncated", False))
    result["deal_history_audit_truncated"] = bool(market_snapshot.get("deal_history_audit_truncated", True))
    result["deal_history_audit_lookback_hours"] = int(market_snapshot.get("deal_history_audit_lookback_hours", 0) or 0)
    # Effective EA capability is fail-closed: missing telemetry, stale heartbeats,
    # identity mismatches, account-mode mismatches and terminal trade-permission blocks clear it.
    result["demo_entry_switch_reported"] = bool(market_snapshot.get("demo_entry_switch_reported", False))
    result["live_entry_switch_reported"] = bool(market_snapshot.get("live_entry_switch_reported", False))
    result["live_long_entry_switch_reported"] = bool(market_snapshot.get("live_long_entry_switch_reported", False))
    # Account-mode-specific EA capabilities are authenticated heartbeat data.
    # Old EAs default to false and therefore cannot authorize REAL entries.
    binding = get_profile_broker(profile_id)
    with get_connection() as db:
        deal_summary = db.execute(
            """SELECT COUNT(*) AS deal_count, MAX(time_msc) AS latest_deal_time_msc
               FROM live_bridge_deals
               WHERE profile_id = ? AND broker = ? AND account_id = ? AND server_name = ?""",
            (profile_id, result["broker"], result["account_id"], str(result.get("server") or "").strip()),
        ).fetchone()
    result["deal_count"] = int(deal_summary["deal_count"] or 0)
    result["latest_deal_time_msc"] = deal_summary["latest_deal_time_msc"]
    expected_server = str(binding.get("server_name") or "").strip()
    observed_server = str(result.get("server") or "").strip()
    expected_account_mode = str(binding.get("account_trade_mode") or "").strip().upper()
    observed_account_mode = str(result.get("account_trade_mode") or "").strip().upper()
    identity_matches = (
        binding.get("broker") == result["broker"]
        and str(binding.get("account_id") or "") == str(result["account_id"] or "")
        and bool(observed_server)
        and (not expected_server or observed_server.casefold() == expected_server.casefold())
        and (not binding.get("terminal_id") or str(binding.get("terminal_id")) == str(result.get("terminal_id") or ""))
        and (not expected_account_mode or expected_account_mode == observed_account_mode)
    )
    if identity_matches:
        with get_connection() as db:
            quote_rows = db.execute(
                "SELECT * FROM live_bridge_quote_ticks WHERE profile_id=?",
                (profile_id,),
            ).fetchall()
        quote_by_symbol = {row["symbol"]: dict(row) for row in quote_rows}
        for instrument in result["instruments"]:
            quote = quote_by_symbol.get(instrument.get("symbol"))
            if (
                quote is not None
                and quote["broker"] == result["broker"]
                and str(quote["account_id"]) == str(result["account_id"])
                and str(quote["server_name"]).casefold() == str(result.get("server") or "").casefold()
                and str(quote["terminal_id"]) == str(result.get("terminal_id") or "")
            ):
                instrument["bid"] = quote["bid"]
                instrument["ask"] = quote["ask"]
                instrument["tick_time_msc"] = quote["tick_time_msc"]
                if all(quote.get(key) is not None for key in (
                    "m1_candle_time_msc", "m1_open", "m1_high", "m1_low", "m1_close",
                )):
                    instrument["current_m1_candle"] = {
                        "timestamp_msc": int(quote["m1_candle_time_msc"]),
                        "open": float(quote["m1_open"]),
                        "high": float(quote["m1_high"]),
                        "low": float(quote["m1_low"]),
                        "close": float(quote["m1_close"]),
                    }
    last_seen = datetime.fromisoformat(result["last_seen_at"])
    age = max(0.0, (datetime.now(timezone.utc) - last_seen).total_seconds())
    fresh = age <= HEARTBEAT_TTL_SECONDS
    connected = bool(result["terminal_connected"]) and bool(result["authenticated"]) and fresh and identity_matches
    account_snapshot_usable = bool(
        connected
        and result.get("account_currency")
        and result.get("equity") is not None
        and result.get("free_margin") is not None
        and result.get("leverage") is not None
    )
    result.update(status="CONNECTED" if connected else "STALE_OR_DISCONNECTED",
                  broker_entry_armed=bool(
                      market_snapshot.get("broker_entry_switch_reported", False)
                      and connected
                      and result.get("account_trade_mode") in {"DEMO", "REAL"}
                      and bool(result.get("trading_allowed"))
                  ),
                  connected=connected, authenticated=bool(result["authenticated"]) and fresh,
                  trading_allowed=bool(result["trading_allowed"]) and connected,
                  account_snapshot_usable=account_snapshot_usable,
                  demo_entry_armed=bool(
                      market_snapshot.get("demo_entry_switch_reported", False)
                      and connected
                      and result.get("account_trade_mode") == "DEMO"
                      and bool(result.get("trading_allowed"))
                  ),
                  live_entry_capable=bool(
                      market_snapshot.get("live_entry_switch_reported", False)
                      and connected
                      and result.get("account_trade_mode") == "REAL"
                      and bool(result.get("trading_allowed"))
                  ),
                  live_long_entry_capable=bool(
                      market_snapshot.get("live_long_entry_switch_reported", False)
                      and connected
                      and result.get("account_trade_mode") == "REAL"
                      and bool(result.get("trading_allowed"))
                  ),
                  heartbeat_age_seconds=round(age, 2), order_submission_enabled=False)
    for instrument in result["instruments"]:
        raw_quote_age = time.time() - instrument["tick_time_msc"] / 1000.0
        quote_clock_valid = raw_quote_age >= -MAX_CLOCK_SKEW_SECONDS
        quote_age = max(0.0, raw_quote_age)
        instrument["quote_age_seconds"] = round(raw_quote_age, 2)
        instrument["quote_fresh"] = bool(quote_clock_valid and quote_age <= MAX_QUOTE_AGE_SECONDS)
        instrument["quote_usable"] = bool(instrument["quote_fresh"] and connected)
    result["blocked_reason"] = ("Profile broker/account selection changed; pair the matching bridge again."
                                if not identity_matches else
                                "Bridge heartbeat is stale; MT5 trading operations are blocked."
                                if not fresh else
                                "Telemetry is current; broker entry submission requires the unified EA switch and KITT execution/risk checks.")
    if not identity_matches:
        result["status"] = "PROFILE_BINDING_MISMATCH"
        result["authenticated"] = False
        result["trading_allowed"] = False
        result["instruments"] = []
        result["instrument_errors"] = {}
        result["positions"] = []
        result["leverage"] = None
        result["used_margin"] = None
        result["free_margin"] = None
        result["account_snapshot_usable"] = False
        result["broker_entry_armed"] = False
        result["demo_entry_armed"] = False
        result["live_entry_capable"] = False
        result["live_long_entry_capable"] = False
        result["deal_count"] = 0
        result["latest_deal_time_msc"] = None
        result["deal_history_truncated"] = True
        result["deal_history_audit_truncated"] = True
        result["deal_history_audit_lookback_hours"] = 0
    return result


def get_bridge_deal_history(
    profile_id: str, limit: int = 500, *, since_time_msc: int | None = None
) -> dict[str, Any]:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10000:
        raise ValueError("Deal history limit must be between 1 and 10000.")
    if since_time_msc is not None and (
        isinstance(since_time_msc, bool)
        or not isinstance(since_time_msc, int)
        or since_time_msc <= 0
    ):
        raise ValueError("Deal history start time must be a positive millisecond timestamp.")
    bridge = get_bridge_status(profile_id)
    if bridge.get("status") == "PROFILE_BINDING_MISMATCH" or bridge.get("status") == "NOT_PAIRED":
        return {
            "profile_id": profile_id,
            "deals": [],
            "deal_count": 0,
            "deal_history_truncated": bridge.get("deal_history_truncated", True),
            "deal_history_audit_truncated": bridge.get("deal_history_audit_truncated", True),
            "deal_history_audit_lookback_hours": bridge.get("deal_history_audit_lookback_hours", 0),
            "connected": False,
        }
    time_filter = " AND time_msc >= ?" if since_time_msc is not None else ""
    server_name = str(bridge.get("server") or "").strip()
    if not server_name:
        return {
            "profile_id": profile_id, "deals": [], "deal_count": 0,
            "deal_history_truncated": True, "deal_history_audit_truncated": True,
            "deal_history_audit_lookback_hours": 0,
            "connected": False,
        }
    parameters: tuple[Any, ...] = (profile_id, bridge["broker"], bridge["account_id"], server_name)
    if since_time_msc is not None:
        parameters += (since_time_msc,)
    with get_connection() as db:
        count_row = db.execute(
            """SELECT COUNT(*) AS deal_count FROM live_bridge_deals
               WHERE profile_id = ? AND broker = ? AND account_id = ? AND server_name = ?""" + time_filter,
            parameters,
        ).fetchone()
        rows = db.execute(
            """SELECT payload_json FROM live_bridge_deals
               WHERE profile_id = ? AND broker = ? AND account_id = ? AND server_name = ?""" + time_filter + """
               ORDER BY time_msc ASC, ticket ASC LIMIT ?""",
            parameters + (limit,),
        ).fetchall()
    return {
        "profile_id": profile_id,
        "deals": [json.loads(row["payload_json"]) for row in rows],
        "deal_count": int(count_row["deal_count"] or 0) if since_time_msc is not None
                     else bridge.get("deal_count", 0),
        "deal_history_truncated": bridge.get("deal_history_truncated", True),
        "deal_history_audit_truncated": bridge.get("deal_history_audit_truncated", True),
        "deal_history_audit_lookback_hours": bridge.get("deal_history_audit_lookback_hours", 0),
        "connected": bridge.get("connected", False),
    }


def get_bridge_market_status(profile_id: str) -> dict[str, Any]:
    bridge = get_bridge_status(profile_id)
    instruments = bridge.get("instruments", [])
    from app.services.market_sessions import get_market_session_from_bridge
    market_director = [
        get_market_session_from_bridge(symbol, bridge)
        for symbol in sorted(SUPPORTED_MARKET_SYMBOLS)
    ]
    return {
        "profile_id": profile_id,
        "bridge_status": bridge.get("status"),
        "connected": bridge.get("connected", False),
        "instruments": instruments,
        "market_sessions": bridge.get("market_sessions", []),
        "market_director": market_director,
        "market_sessions": bridge.get("market_sessions", []),
        "instrument_errors": bridge.get("instrument_errors", {}),
        "positions": bridge.get("positions", []),
        "leverage": bridge.get("leverage"),
        "used_margin": bridge.get("used_margin"),
        "free_margin": bridge.get("free_margin"),
        "account_snapshot_usable": bridge.get("account_snapshot_usable", False),
        "deal_count": bridge.get("deal_count", 0),
        "latest_deal_time_msc": bridge.get("latest_deal_time_msc"),
        "deal_history_truncated": bridge.get("deal_history_truncated", False),
        "deal_history_audit_truncated": bridge.get("deal_history_audit_truncated", True),
        "deal_history_audit_lookback_hours": bridge.get("deal_history_audit_lookback_hours", 0),
        "market_data_only": True,
        "order_submission_enabled": False,
    }

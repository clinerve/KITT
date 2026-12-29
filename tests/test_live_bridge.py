import pytest
from app.live.bridge import BridgeAuthenticationError, sign_bridge_message, verify_bridge_signature

SECRET = "test-only-bridge-secret-that-is-at-least-32-bytes"
BODY = b'{"broker":"HEADWAY","account_id":"12345"}'

def test_bridge_signature_accepts_valid_fresh_request():
    timestamp, nonce = "1765380000", "nonce_for_test_0001"
    signature = sign_bridge_message(SECRET, timestamp, nonce, "POST", "/live-api/profiles/default/bridge/heartbeat", BODY)
    verify_bridge_signature(SECRET, timestamp, nonce, "POST", "/live-api/profiles/default/bridge/heartbeat", BODY, signature, now=1765380000)

def test_bridge_signature_rejects_tampered_body():
    timestamp, nonce = "1765380000", "nonce_for_test_0002"
    signature = sign_bridge_message(SECRET, timestamp, nonce, "POST", "/live-api/profiles/default/bridge/heartbeat", BODY)
    with pytest.raises(BridgeAuthenticationError, match="signature is invalid"):
        verify_bridge_signature(SECRET, timestamp, nonce, "POST", "/live-api/profiles/default/bridge/heartbeat", BODY + b" ", signature, now=1765380000)

def test_bridge_signature_rejects_stale_request():
    timestamp, nonce = "1765380000", "nonce_for_test_0003"
    signature = sign_bridge_message(SECRET, timestamp, nonce, "POST", "/live-api/profiles/default/bridge/heartbeat", BODY)
    with pytest.raises(BridgeAuthenticationError, match="clock window"):
        verify_bridge_signature(SECRET, timestamp, nonce, "POST", "/live-api/profiles/default/bridge/heartbeat", BODY, signature, now=1765380100)

def test_bridge_signature_rejects_short_secret():
    with pytest.raises(BridgeAuthenticationError, match="at least 32"):
        sign_bridge_message("too-short", "1765380000", "nonce_for_test_0004", "POST", "/live-api/profiles/default/bridge/heartbeat", BODY)


def test_bridge_signature_is_bound_to_http_path():
    timestamp, nonce = "1765380000", "nonce_for_test_0005"
    signature = sign_bridge_message(SECRET, timestamp, nonce, "POST", "/live-api/profiles/a/bridge/heartbeat", BODY)
    with pytest.raises(BridgeAuthenticationError, match="signature is invalid"):
        verify_bridge_signature(SECRET, timestamp, nonce, "POST", "/live-api/profiles/b/bridge/heartbeat", BODY, signature, now=1765380000)

def test_bridge_nonce_cannot_be_consumed_twice():
    import uuid
    from app.live.bridge import consume_bridge_nonce
    nonce = "nonce_" + uuid.uuid4().hex
    consume_bridge_nonce(nonce)
    with pytest.raises(BridgeAuthenticationError, match="already been used"):
        consume_bridge_nonce(nonce)


def test_bridge_status_fails_closed_after_profile_account_replacement():
    import uuid
    from app.api.live_routes import BridgeHeartbeatRequest
    from app.db.database import get_connection
    from app.live.accounts import bind_profile_broker, initialise_broker_profile_schema
    from app.live.bridge import get_bridge_status, initialise_live_bridge_schema, record_bridge_heartbeat

    profile_id = "bridge-test-" + uuid.uuid4().hex
    initialise_broker_profile_schema()
    initialise_live_bridge_schema()
    try:
        bind_profile_broker(profile_id, "HEADWAY", "headway-account-001")
        payload = BridgeHeartbeatRequest(
            broker="HEADWAY", account_id="headway-account-001",
            terminal_id="terminal-instance-test",
            terminal_connected=True, authenticated=True, trading_allowed=True,
            account_currency="USD", balance=100.0, equity=100.0,
            leverage=1000, used_margin=25.0, free_margin=75.0,
            server="Headway-Real", platform="MT5",
            instruments=[{
                "symbol": "XAUUSD", "broker_symbol": "XAUUSD",
                "bid": 2300.0, "ask": 2300.2,
                "tick_time_msc": 1765380000000, "digits": 2,
                "point": 0.01, "trade_tick_size": 0.01,
                "trade_tick_value": 1.0, "trade_tick_value_loss": 1.0,
                "contract_size": 100.0, "currency_profit": "USD",
                "currency_margin": "USD", "volume_min": 0.01,
                "volume_max": 100.0, "volume_step": 0.01,
                "trade_mode": 4, "visible": True,
            }],
            positions=[{
                "ticket": "1001001", "position_id": "9009001",
                "symbol": "XAUUSD", "direction": "BUY", "volume": 0.01,
                "price_open": 2300.0, "price_current": 2301.0,
                "profit": 10.0, "swap": 0.0, "magic": 0,
                "opened_at_msc": 1765380000000,
            }],
            deals=[{
                "ticket": "2002002", "position_id": "9009001",
                "symbol": "XAUUSD", "direction": "BUY", "entry": "IN",
                "volume": 0.01, "price": 2300.0, "profit": 0.0,
                "commission": -0.5, "swap": 0.0, "fee": 0.0,
                "magic": 0, "time_msc": 1765380000000,
            }],
        )
        first = record_bridge_heartbeat(profile_id, payload)
        assert first["terminal_id"] == "terminal-instance-test"
        assert first["connected"] is True
        assert first["order_submission_enabled"] is False

        bind_profile_broker(profile_id, "EXNESS", "exness-account-002", replace_existing=True)
        stale_identity = get_bridge_status(profile_id)
        assert stale_identity["status"] == "PROFILE_BINDING_MISMATCH"
        assert stale_identity["connected"] is False
        assert stale_identity["authenticated"] is False
        assert stale_identity["trading_allowed"] is False
        assert stale_identity["order_submission_enabled"] is False
        assert stale_identity["instruments"] == []
        assert stale_identity["positions"] == []
        assert stale_identity["leverage"] is None
        assert stale_identity["used_margin"] is None
        assert stale_identity["free_margin"] is None
        assert stale_identity["account_snapshot_usable"] is False
        assert stale_identity["deal_count"] == 0
        assert stale_identity["deal_history_truncated"] is True
    finally:
        with get_connection() as db:
            db.execute("DELETE FROM live_bridge_deals WHERE profile_id = ?", (profile_id,))
            db.execute("DELETE FROM live_bridge_heartbeats WHERE profile_id = ?", (profile_id,))
            db.execute("DELETE FROM live_broker_profiles WHERE profile_id = ?", (profile_id,))


def test_live_workspace_uses_current_mt5_account_mode_without_profile_mode_lock():
    import uuid
    from app.api.live_routes import BridgeHeartbeatRequest
    from app.db.database import get_connection
    from app.live.accounts import bind_profile_broker, initialise_broker_profile_schema
    from app.live.bridge import get_bridge_status, initialise_live_bridge_schema, record_bridge_heartbeat

    profile_id = "mode-switch-" + uuid.uuid4().hex
    initialise_broker_profile_schema()
    initialise_live_bridge_schema()
    try:
        bind_profile_broker(
            profile_id, "HEADWAY", "headway-account",
            server_name="Headway-Demo", account_trade_mode="DEMO",
        )
        # Changing the reported MT5 account mode must not require replacing
        # the single Live workspace's broker binding.
        bind_profile_broker(
            profile_id, "HEADWAY", "headway-account",
            server_name="Headway-Demo", account_trade_mode="REAL",
        )
        heartbeat = BridgeHeartbeatRequest(
            broker="HEADWAY", account_id="headway-account",
            terminal_id="terminal-instance-mode-switch",
            terminal_connected=True, authenticated=True, trading_allowed=True,
            account_trade_mode="DEMO", server="Headway-Demo",
            broker_entry_armed=True,
        )
        record_bridge_heartbeat(profile_id, heartbeat)
        assert get_bridge_status(profile_id)["account_trade_mode"] == "DEMO"

        # Account mode is reported by the authenticated MT5 terminal. It must
        # not be pinned as a separate KITT workspace/profile permission.
        real_heartbeat = heartbeat.model_copy(update={"account_trade_mode": "REAL"})
        record_bridge_heartbeat(profile_id, real_heartbeat)
        status = get_bridge_status(profile_id)
        assert status["connected"] is True
        assert status["authenticated"] is True
        assert status["account_trade_mode"] == "REAL"
        assert status["broker_entry_armed"] is True
    finally:
        with get_connection() as db:
            db.execute("DELETE FROM live_bridge_heartbeats WHERE profile_id=?", (profile_id,))
            db.execute("DELETE FROM live_broker_profiles WHERE profile_id=?", (profile_id,))


def test_bridge_account_switch_attempt_invalidates_previous_profile_snapshot():
    import uuid
    from app.api.live_routes import BridgeHeartbeatRequest
    from app.db.database import get_connection
    from app.live.accounts import bind_profile_broker, initialise_broker_profile_schema
    from app.live.bridge import get_bridge_status, initialise_live_bridge_schema, record_bridge_heartbeat

    profile_id = "account-switch-drift-" + uuid.uuid4().hex
    initialise_broker_profile_schema()
    initialise_live_bridge_schema()
    try:
        bind_profile_broker(
            profile_id, "HEADWAY", "headway-demo-account",
            server_name="Headway-Demo", account_trade_mode="DEMO",
        )
        heartbeat = BridgeHeartbeatRequest(
            broker="HEADWAY", account_id="headway-demo-account",
            terminal_id="terminal-instance-switch-drift",
            terminal_connected=True, authenticated=True,
            account_trade_mode="DEMO", server="Headway-Demo",
        )
        record_bridge_heartbeat(profile_id, heartbeat)
        switched = heartbeat.model_copy(update={"account_id": "different-account"})
        with pytest.raises(ValueError, match="broker/account identity"):
            record_bridge_heartbeat(profile_id, switched)
        status = get_bridge_status(profile_id)
        assert status["connected"] is False
        assert status["authenticated"] is False
        assert status["trading_allowed"] is False
    finally:
        with get_connection() as db:
            db.execute("DELETE FROM live_bridge_heartbeats WHERE profile_id=?", (profile_id,))
            db.execute("DELETE FROM live_broker_profiles WHERE profile_id=?", (profile_id,))


def test_bridge_rejects_invalid_instrument_quote_and_volume():
    import uuid
    from app.api.live_routes import BridgeHeartbeatRequest, InstrumentSnapshot
    from app.live.accounts import bind_profile_broker, initialise_broker_profile_schema
    from app.live.bridge import record_bridge_heartbeat, initialise_live_bridge_schema
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        InstrumentSnapshot(
            symbol="EURUSD", broker_symbol="EURUSD", bid=1.1, ask=1.099,
            tick_time_msc=1765380000000, digits=5, point=0.00001,
            trade_tick_size=0.00001, trade_tick_value=1.0,
            volume_min=0.01, volume_max=10.0, volume_step=0.01,
            trade_mode=4, visible=True,
        )
    with pytest.raises(ValidationError):
        InstrumentSnapshot(
            symbol="EURUSD", broker_symbol="EURUSD", bid=1.1, ask=1.1001,
            tick_time_msc=1765380000000, digits=5, point=0.00001,
            trade_tick_size=0.00001, trade_tick_value=1.0,
            volume_min=0.1, volume_max=0.01, volume_step=0.01,
            trade_mode=4, visible=True,
        )



def test_bridge_requires_explicit_state_when_broker_session_is_marked_known():
    from app.api.live_routes import InstrumentSnapshot
    from pydantic import ValidationError

    values = {
        "symbol": "EURUSD", "broker_symbol": "EURUSD",
        "bid": 1.1, "ask": 1.1001, "tick_time_msc": 1765380000000,
        "digits": 5, "point": 0.00001, "trade_tick_size": 0.00001,
        "trade_tick_value": 1.0, "volume_min": 0.01,
        "volume_max": 100.0, "volume_step": 0.01,
        "trade_mode": 4, "visible": True, "trade_session_known": True,
    }
    with pytest.raises(ValidationError, match="known broker trade session"):
        InstrumentSnapshot(**values)

    snapshot = InstrumentSnapshot(**values, trade_session_open=False)
    assert snapshot.trade_session_known is True
    assert snapshot.trade_session_open is False



def test_bridge_stores_canonical_market_snapshot_and_volume_rules():
    import uuid
    from app.api.live_routes import BridgeHeartbeatRequest
    from app.db.database import get_connection
    from app.live.accounts import bind_profile_broker, initialise_broker_profile_schema
    from app.live.bridge import get_bridge_market_status, initialise_live_bridge_schema, record_bridge_heartbeat

    profile_id = "market-test-" + uuid.uuid4().hex
    initialise_broker_profile_schema()
    initialise_live_bridge_schema()
    try:
        bind_profile_broker(profile_id, "HEADWAY", "headway-market-account")
        payload = BridgeHeartbeatRequest(
            broker="HEADWAY", account_id="headway-market-account",
            terminal_connected=True, authenticated=True, trading_allowed=True,
            account_currency="USD", balance=100.0, equity=100.0, server="Headway-Real",
            instruments=[{
                "symbol": "EURUSD", "broker_symbol": "EURUSD.raw",
                "trade_session_known": True, "trade_session_open": False,
                "bid": 1.1, "ask": 1.1001, "tick_time_msc": 1765380000000,
                "digits": 5, "point": 0.00001, "trade_tick_size": 0.00001,
                "trade_tick_value": 1.0, "volume_min": 0.01, "volume_max": 100.0,
                "volume_step": 0.01, "trade_mode": 4, "visible": True,
            }],
            instrument_errors={"XAUUSD": "Broker symbol not found."},
        )
        result = record_bridge_heartbeat(profile_id, payload)
        assert result["instruments"][0]["symbol"] == "EURUSD"
        assert result["instruments"][0]["broker_symbol"] == "EURUSD.raw"
        assert result["instruments"][0]["volume_step"] == 0.01
        assert result["instruments"][0]["trade_session_known"] is True
        assert result["instruments"][0]["trade_session_open"] is False
        market = get_bridge_market_status(profile_id)
        assert market["market_data_only"] is True
        assert market["order_submission_enabled"] is False
        assert market["instrument_errors"]["XAUUSD"] == "Broker symbol not found."
    finally:
        with get_connection() as db:
            db.execute("DELETE FROM live_bridge_heartbeats WHERE profile_id = ?", (profile_id,))
            db.execute("DELETE FROM live_broker_profiles WHERE profile_id = ?", (profile_id,))


def test_bridge_marks_future_dated_ticks_unusable():
    import time
    import uuid
    from app.api.live_routes import BridgeHeartbeatRequest
    from app.db.database import get_connection
    from app.live.accounts import bind_profile_broker, initialise_broker_profile_schema
    from app.live.bridge import initialise_live_bridge_schema, record_bridge_heartbeat

    profile_id = "future-tick-" + uuid.uuid4().hex
    initialise_broker_profile_schema()
    initialise_live_bridge_schema()
    try:
        bind_profile_broker(profile_id, "HEADWAY", "future-tick-account", server_name="Headway-Demo")
        payload = BridgeHeartbeatRequest(
            broker="HEADWAY", account_id="future-tick-account", server="Headway-Demo",
            terminal_connected=True, authenticated=True, trading_allowed=True,
            instruments=[{
                "symbol": "EURUSD", "broker_symbol": "EURUSD",
                "bid": 1.1, "ask": 1.1001,
                "tick_time_msc": int((time.time() + 300) * 1000),
                "digits": 5, "point": 0.00001, "trade_tick_size": 0.00001,
                "trade_tick_value": 1.0, "volume_min": 0.01, "volume_max": 100.0,
                "volume_step": 0.01, "trade_mode": 4, "visible": True,
            }],
        )
        result = record_bridge_heartbeat(profile_id, payload)
        assert result["instruments"][0]["quote_fresh"] is False
        assert result["instruments"][0]["quote_usable"] is False
    finally:
        with get_connection() as db:
            db.execute("DELETE FROM live_bridge_heartbeats WHERE profile_id = ?", (profile_id,))
            db.execute("DELETE FROM live_broker_profiles WHERE profile_id = ?", (profile_id,))



def test_bridge_persists_authenticated_open_positions_without_enabling_orders():
    import time
    import uuid
    from app.api.live_routes import BridgeHeartbeatRequest
    from app.db.database import get_connection
    from app.live.accounts import bind_profile_broker, initialise_broker_profile_schema
    from app.live.bridge import (
        get_bridge_deal_history,
        get_bridge_market_status,
        initialise_live_bridge_schema,
        record_bridge_heartbeat,
    )

    profile_id = "positions-test-" + uuid.uuid4().hex
    initialise_broker_profile_schema()
    initialise_live_bridge_schema()
    try:
        bind_profile_broker(profile_id, "HEADWAY", "headway-position-account")
        payload = BridgeHeartbeatRequest(
            broker="HEADWAY",
            account_id="headway-position-account",
            terminal_connected=True,
            authenticated=True,
            trading_allowed=True,
            account_currency="USD",
            balance=15000.0,
            equity=15010.0,
            leverage=1000,
            used_margin=250.0,
            free_margin=14760.0,
            server="Headway-Demo",
            deal_history_truncated=False,
            instruments=[{
                "symbol": "XAUUSD",
                "broker_symbol": "XAUUSD",
                "bid": 2300.0,
                "ask": 2300.2,
                "tick_time_msc": int(time.time() * 1000),
                "digits": 2,
                "point": 0.01,
                "trade_tick_size": 0.01,
                "trade_tick_value": 1.0,
                "trade_tick_value_profit": 1.0,
                "trade_tick_value_loss": 1.0,
                "contract_size": 100.0,
                "margin_per_lot_buy": 230.0,
                "margin_per_lot_sell": 231.0,
                "currency_profit": "USD",
                "currency_margin": "USD",
                "volume_min": 0.01,
                "volume_max": 100.0,
                "volume_step": 0.01,
                "trade_mode": 4,
                "visible": True,
            }],
            positions=[{
                "ticket": "1001001",
                "position_id": "9009001",
                "symbol": "XAUUSD",
                "direction": "BUY",
                "volume": 0.01,
                "price_open": 2300.0,
                "price_current": 2301.0,
                "profit": 10.0,
                "swap": -0.2,
                "stop_loss": 2290.0,
                "take_profit": 2310.0,
                "magic": 0,
                "comment": "manual terminal position",
                "opened_at_msc": int(time.time() * 1000),
            }],
            deals=[{
                "ticket": "2002002",
                "position_id": "9009001",
                "symbol": "XAUUSD",
                "direction": "BUY",
                "entry": "OUT",
                "volume": 0.01,
                "price": 2301.0,
                "profit": 10.0,
                "commission": -0.5,
                "swap": -0.2,
                "fee": 0.0,
                "magic": 0,
                "comment": "manual terminal deal",
                "time_msc": int(time.time() * 1000),
            }],
        )

        assert payload.used_margin == 250.0
        assert payload.free_margin == 14760.0
        result = record_bridge_heartbeat(profile_id, payload)
        assert result["used_margin"] == 250.0
        assert result["free_margin"] == 14760.0
        assert result["positions"][0]["ticket"] == "1001001"
        assert result["positions"][0]["symbol"] == "XAUUSD"
        assert result["order_submission_enabled"] is False

        record_bridge_heartbeat(profile_id, payload.model_copy(update={"deals": []}))
        market = get_bridge_market_status(profile_id)
        assert market["positions"][0]["profit"] == 10.0
        assert market["leverage"] == 1000
        assert market["used_margin"] == 250.0
        assert market["free_margin"] == 14760.0
        assert market["account_snapshot_usable"] is True
        assert market["instruments"][0]["contract_size"] == 100.0
        assert market["instruments"][0]["trade_tick_value_loss"] == 1.0
        assert market["instruments"][0]["margin_per_lot_buy"] == 230.0
        assert market["instruments"][0]["margin_per_lot_sell"] == 231.0
        history = get_bridge_deal_history(profile_id, limit=10)
        assert history["deals"][0]["ticket"] == "2002002"
        assert history["deals"][0]["commission"] == -0.5
        assert history["deal_count"] == 1
        assert history["deal_history_truncated"] is False
        from app.api.live_routes import read_bridge_deal_history
        route_result = read_bridge_deal_history(profile_id, limit=10)
        assert route_result["history"]["deals"][0]["ticket"] == "2002002"
        assert market["deal_count"] == 1
        assert market["market_data_only"] is True
        assert market["order_submission_enabled"] is False
    finally:
        with get_connection() as db:
            db.execute("DELETE FROM live_bridge_deals WHERE profile_id = ?", (profile_id,))
            db.execute("DELETE FROM live_bridge_heartbeats WHERE profile_id = ?", (profile_id,))
            db.execute("DELETE FROM live_broker_profiles WHERE profile_id = ?", (profile_id,))


def test_bridge_rejects_positions_from_unauthenticated_heartbeat():
    from pydantic import ValidationError
    from app.api.live_routes import BridgeHeartbeatRequest

    with pytest.raises(ValidationError, match="cannot report positions"):
        BridgeHeartbeatRequest(
            broker="HEADWAY",
            account_id="headway-position-account",
            terminal_connected=True,
            authenticated=False,
            positions=[{
                "ticket": "1001001",
                "position_id": "9009001",
                "symbol": "XAUUSD",
                "direction": "BUY",
                "volume": 0.01,
                "price_open": 2300.0,
                "price_current": 2301.0,
                "profit": 10.0,
                "swap": 0.0,
                "magic": 0,
                "opened_at_msc": 1765380000000,
            }],
        )


def test_bridge_rejects_duplicate_position_tickets():
    from pydantic import ValidationError
    from app.api.live_routes import BridgeHeartbeatRequest

    position = {
        "ticket": "1001001",
        "position_id": "9009001",
        "symbol": "EURUSD",
        "direction": "SELL",
        "volume": 0.02,
        "price_open": 1.1,
        "price_current": 1.099,
        "profit": 2.0,
        "swap": 0.0,
        "magic": 0,
        "opened_at_msc": 1765380000000,
    }
    with pytest.raises(ValidationError, match="duplicate open-position tickets"):
        BridgeHeartbeatRequest(
            broker="HEADWAY",
            account_id="headway-position-account",
            terminal_connected=True,
            authenticated=True,
            positions=[position, position],
        )



def test_bridge_rejects_deal_history_from_unauthenticated_heartbeat():
    from pydantic import ValidationError
    from app.api.live_routes import BridgeHeartbeatRequest

    with pytest.raises(ValidationError, match="cannot report deal history"):
        BridgeHeartbeatRequest(
            broker="HEADWAY",
            account_id="headway-position-account",
            terminal_connected=True,
            authenticated=False,
            deals=[{
                "ticket": "2002002",
                "position_id": "9009001",
                "symbol": "XAUUSD",
                "direction": "BUY",
                "entry": "OUT",
                "volume": 0.01,
                "price": 2301.0,
                "profit": 10.0,
                "commission": -0.5,
                "swap": -0.2,
                "fee": 0.0,
                "magic": 0,
                "time_msc": 1765380000000,
            }],
        )


def test_bridge_rejects_duplicate_deal_tickets():
    from pydantic import ValidationError
    from app.api.live_routes import BridgeHeartbeatRequest

    deal = {
        "ticket": "2002002",
        "position_id": "9009001",
        "symbol": "EURUSD",
        "direction": "SELL",
        "entry": "OUT",
        "volume": 0.02,
        "price": 1.099,
        "profit": 2.0,
        "commission": -0.1,
        "swap": 0.0,
        "fee": 0.0,
        "magic": 0,
        "time_msc": 1765380000000,
    }
    with pytest.raises(ValidationError, match="duplicate deal tickets"):
        BridgeHeartbeatRequest(
            broker="HEADWAY",
            account_id="headway-position-account",
            terminal_connected=True,
            authenticated=True,
            deals=[deal, deal],
        )



def test_bridge_deal_history_endpoint_rejects_invalid_limit():
    from fastapi import HTTPException
    from app.api.live_routes import read_bridge_deal_history

    with pytest.raises(HTTPException) as error:
        read_bridge_deal_history("default", limit=0)
    assert error.value.status_code == 422



def test_bridge_rejects_negative_account_margin():
    from pydantic import ValidationError
    from app.api.live_routes import BridgeHeartbeatRequest

    with pytest.raises(ValidationError):
        BridgeHeartbeatRequest(
            broker="HEADWAY",
            account_id="headway-margin-account",
            terminal_connected=True,
            authenticated=True,
            used_margin=-1,
            free_margin=100,
        )



def test_live_bridge_schema_migrates_legacy_account_snapshot_columns(tmp_path, monkeypatch):
    import sqlite3
    from app.db import database
    from app.live.bridge import initialise_live_bridge_schema

    path = tmp_path / "legacy-bridge.db"
    monkeypatch.setattr(database, "DATABASE_PATH", path)
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE live_bridge_heartbeats (
            profile_id TEXT PRIMARY KEY,
            broker TEXT NOT NULL,
            account_id TEXT NOT NULL,
            terminal_connected INTEGER NOT NULL,
            authenticated INTEGER NOT NULL,
            trading_allowed INTEGER NOT NULL,
            account_currency TEXT,
            balance REAL,
            equity REAL,
            server TEXT,
            platform TEXT NOT NULL DEFAULT 'MT5',
            last_seen_at TEXT NOT NULL,
            instruments_json TEXT NOT NULL DEFAULT '{}'
        )""")

    initialise_live_bridge_schema()
    with sqlite3.connect(path) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(live_bridge_heartbeats)")}
    assert {"leverage", "used_margin", "free_margin"}.issubset(columns)



def test_bridge_deal_history_filters_and_counts_only_session_window(tmp_path, monkeypatch):
    import json
    from app.db import database
    from app.live import bridge as bridge_module

    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "deal-history.db")
    bridge_module.initialise_live_bridge_schema()
    monkeypatch.setattr(bridge_module, "get_bridge_status", lambda profile_id: {
        "status": "CONNECTED", "connected": True, "broker": "HEADWAY",
        "account_id": "account-1", "server": "Headway-Demo", "deal_count": 1200,
        "deal_history_truncated": False,
    })
    with database.get_connection() as db:
        for index, timestamp in enumerate((1000, 2000, 3000, 4000)):
            deal = {"ticket": str(index + 1), "time_msc": timestamp}
            db.execute("""INSERT INTO live_bridge_deals (
                profile_id, broker, account_id, server_name, ticket, position_id, symbol,
                time_msc, payload_json, first_seen_at, last_seen_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
                "default", "HEADWAY", "account-1", "Headway-Demo", str(index + 1), "position-1",
                "XAUUSD", timestamp, json.dumps(deal), "now", "now",
            ))

    result = bridge_module.get_bridge_deal_history(
        "default", limit=1000, since_time_msc=2500,
    )
    assert result["deal_count"] == 2
    assert [deal["ticket"] for deal in result["deals"]] == ["3", "4"]
    assert result["connected"] is True


def test_bridge_deal_history_rejects_invalid_session_start_timestamp():
    from app.live.bridge import get_bridge_deal_history

    with pytest.raises(ValueError, match="positive millisecond timestamp"):
        get_bridge_deal_history("default", since_time_msc=0)


def test_legacy_heartbeat_defaults_both_broker_snapshots_to_incomplete():
    from app.api.live_routes import BridgeHeartbeatRequest

    payload = BridgeHeartbeatRequest(
        broker="HEADWAY", account_id="legacy-demo",
        terminal_connected=True, authenticated=True,
    )
    assert payload.positions_truncated is True
    assert payload.deal_history_truncated is True



def test_bridge_deal_history_replay_after_client_retry_is_idempotent():
    import time
    import uuid
    from app.api.live_routes import BridgeHeartbeatRequest
    from app.db.database import get_connection
    from app.live.accounts import bind_profile_broker, initialise_broker_profile_schema
    from app.live.bridge import (
        get_bridge_deal_history,
        initialise_live_bridge_schema,
        record_bridge_heartbeat,
    )

    profile_id = "deal-replay-" + uuid.uuid4().hex
    initialise_broker_profile_schema()
    initialise_live_bridge_schema()
    try:
        bind_profile_broker(profile_id, "HEADWAY", "headway-replay-account", server_name="Headway-Demo")
        payload = BridgeHeartbeatRequest(
            broker="HEADWAY",
            account_id="headway-replay-account",
            server="Headway-Demo",
            terminal_connected=True,
            authenticated=True,
            deal_history_truncated=False,
            deals=[{
                "ticket": "778899001",
                "position_id": "667788990",
                "symbol": "XAUUSD",
                "direction": "SELL",
                "entry": "OUT",
                "volume": 0.02,
                "price": 2310.5,
                "profit": 21.0,
                "commission": -0.7,
                "swap": -0.1,
                "fee": 0.0,
                "magic": 6121101,
                "comment": "KQREPLAY:close",
                "time_msc": int(time.time() * 1000),
            }],
        )

        # Simulates the EA retrying after the server accepted the batch but
        # the terminal did not durably checkpoint its cursor.
        record_bridge_heartbeat(profile_id, payload)
        record_bridge_heartbeat(profile_id, payload)

        history = get_bridge_deal_history(profile_id, limit=10)
        assert history["deal_count"] == 1
        assert len(history["deals"]) == 1
        assert history["deals"][0]["ticket"] == "778899001"
        assert history["deals"][0]["profit"] == 21.0
    finally:
        with get_connection() as db:
            db.execute("DELETE FROM live_bridge_deals WHERE profile_id = ?", (profile_id,))
            db.execute("DELETE FROM live_bridge_heartbeats WHERE profile_id = ?", (profile_id,))
            db.execute("DELETE FROM live_broker_profiles WHERE profile_id = ?", (profile_id,))



def test_bridge_deal_history_supports_large_recovered_account_window():
    from app.live.bridge import get_bridge_deal_history

    # A 90-day bootstrap can exceed the old 1,000-row reconciliation ceiling.
    # The caller still fails closed if the actual retained history exceeds this cap.
    result = get_bridge_deal_history("unpaired-profile", limit=10000)
    assert result["deal_count"] == 0
    assert result["deals"] == []


def test_legacy_bridge_heartbeat_account_mode_defaults_to_unknown():
    from app.api.live_routes import BridgeHeartbeatRequest

    payload = BridgeHeartbeatRequest(
        broker="HEADWAY", account_id="legacy-demo",
        terminal_connected=True, authenticated=True,
    )

    assert payload.account_trade_mode == "UNKNOWN"
    assert payload.broker_entry_armed is False
    assert payload.demo_entry_armed is False


def test_bridge_persists_verified_demo_account_mode():
    import uuid
    from app.api.live_routes import BridgeHeartbeatRequest
    from app.db.database import get_connection
    from app.live.accounts import bind_profile_broker, initialise_broker_profile_schema
    from app.live.bridge import (
        get_bridge_status, initialise_live_bridge_schema, record_bridge_heartbeat,
    )

    profile_id = "account-mode-" + uuid.uuid4().hex
    initialise_broker_profile_schema()
    initialise_live_bridge_schema()
    try:
        bind_profile_broker(profile_id, "HEADWAY", "headway-demo-mode-account")
        payload = BridgeHeartbeatRequest(
            broker="HEADWAY", account_id="headway-demo-mode-account",
            terminal_connected=True, authenticated=True, trading_allowed=True,
            account_trade_mode="DEMO", server="Headway-Demo",
            broker_entry_armed=True,
        )
        result = record_bridge_heartbeat(profile_id, payload)
        status = get_bridge_status(profile_id)
        assert result["account_trade_mode"] == "DEMO"
        assert status["account_trade_mode"] == "DEMO"
        assert status["broker_entry_armed"] is True
        assert result["order_submission_enabled"] is True
    finally:
        with get_connection() as db:
            db.execute("DELETE FROM live_bridge_heartbeats WHERE profile_id = ?", (profile_id,))
            db.execute("DELETE FROM live_broker_profiles WHERE profile_id = ?", (profile_id,))



def test_legacy_deal_rows_without_server_attribution_are_excluded(tmp_path, monkeypatch):
    import json
    from app.db import database
    from app.live import bridge as bridge_module

    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "legacy-deals.db")
    bridge_module.initialise_live_bridge_schema()
    monkeypatch.setattr(bridge_module, "get_bridge_status", lambda profile_id: {
        "status": "CONNECTED", "connected": True, "broker": "HEADWAY",
        "account_id": "account-1", "server": "Headway-Demo", "deal_count": 0,
        "deal_history_truncated": False,
    })
    with database.get_connection() as db:
        db.execute("""INSERT INTO live_bridge_deals (
            profile_id, broker, account_id, ticket, position_id, symbol,
            time_msc, payload_json, first_seen_at, last_seen_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
            "default", "HEADWAY", "account-1", "legacy-ticket", "position-1",
            "XAUUSD", 1000, json.dumps({"ticket": "legacy-ticket"}), "now", "now",
        ))
    result = bridge_module.get_bridge_deal_history("default", limit=10)
    assert result["deals"] == []
    assert result["deal_count"] == 0



def test_bridge_deal_history_isolated_by_exact_mt5_server(tmp_path, monkeypatch):
    import json
    from app.db import database
    from app.live import bridge as bridge_module

    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "server-isolation.db")
    bridge_module.initialise_live_bridge_schema()
    monkeypatch.setattr(bridge_module, "get_bridge_status", lambda profile_id: {
        "status": "CONNECTED", "connected": True, "broker": "HEADWAY",
        "account_id": "account-1", "server": "Headway-Demo", "deal_count": 1,
        "deal_history_truncated": False,
    })
    with database.get_connection() as db:
        for ticket, server in (("demo-deal", "Headway-Demo"), ("other-deal", "Headway-Real")):
            deal = {"ticket": ticket, "time_msc": 2000}
            db.execute("""INSERT INTO live_bridge_deals (
                profile_id, broker, account_id, server_name, ticket, position_id, symbol,
                time_msc, payload_json, first_seen_at, last_seen_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
                "default", "HEADWAY", "account-1", server, ticket, "position-1",
                "XAUUSD", 2000, json.dumps(deal), "now", "now",
            ))

    result = bridge_module.get_bridge_deal_history("default", limit=10)
    assert [deal["ticket"] for deal in result["deals"]] == ["demo-deal"]
    assert result["deal_count"] == 1



def test_bridge_refuses_cross_server_deal_ticket_collision(tmp_path, monkeypatch):
    import json
    import time
    now_msc = int(time.time() * 1_000)
    from app.db import database
    from app.live import bridge as bridge_module
    from app.api.live_routes import BridgeHeartbeatRequest

    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "server-ticket-collision.db")
    bridge_module.initialise_live_bridge_schema()
    monkeypatch.setattr(bridge_module, "get_profile_broker", lambda profile_id: {
        "broker": "HEADWAY", "account_id": "account-1", "server_name": "Headway-Real",
    })
    with database.get_connection() as db:
        db.execute("""INSERT INTO live_bridge_deals (
            profile_id, broker, account_id, server_name, ticket, position_id, symbol,
            time_msc, payload_json, first_seen_at, last_seen_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
            "default", "HEADWAY", "account-1", "Headway-Demo", "same-ticket",
            "position-1", "XAUUSD", now_msc, json.dumps({"ticket": "same-ticket"}),
            "now", "now",
        ))
    payload = BridgeHeartbeatRequest(
        broker="HEADWAY", account_id="account-1", server="Headway-Real",
        terminal_connected=True, authenticated=True,
        deals=[{
            "ticket": "same-ticket", "position_id": "position-1", "symbol": "XAUUSD",
            "direction": "BUY", "entry": "OUT", "volume": 0.01, "price": 2300.0,
            "profit": 0.0, "commission": 0.0, "swap": 0.0, "fee": 0.0,
            "magic": 1, "comment": "test", "time_msc": now_msc,
        }],
    )
    result = bridge_module.record_bridge_heartbeat("default", payload)
    assert result["connected"] is True
    with database.get_connection() as db:
        rows = db.execute(
            "SELECT server_name FROM live_bridge_deals WHERE profile_id=? AND ticket=? ORDER BY server_name",
            ("default", "same-ticket"),
        ).fetchall()
    assert [row["server_name"] for row in rows] == ["Headway-Demo", "Headway-Real"]



def test_bridge_refuses_same_server_deal_ticket_collision_across_accounts(tmp_path, monkeypatch):
    import json
    import time
    now_msc = int(time.time() * 1_000)
    from app.db import database
    from app.live import bridge as bridge_module
    from app.api.live_routes import BridgeHeartbeatRequest

    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "account-ticket-collision.db")
    bridge_module.initialise_live_bridge_schema()
    monkeypatch.setattr(bridge_module, "get_profile_broker", lambda profile_id: {
        "broker": "HEADWAY", "account_id": "account-2", "server_name": "Headway-Demo",
    })
    with database.get_connection() as db:
        db.execute("""INSERT INTO live_bridge_deals (
            profile_id, broker, account_id, server_name, ticket, position_id, symbol,
            time_msc, payload_json, first_seen_at, last_seen_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
            "default", "HEADWAY", "account-1", "Headway-Demo", "same-ticket",
            "position-1", "XAUUSD", now_msc, json.dumps({"ticket": "same-ticket"}),
            "now", "now",
        ))
    payload = BridgeHeartbeatRequest(
        broker="HEADWAY", account_id="account-2", server="Headway-Demo",
        terminal_connected=True, authenticated=True,
        deals=[{
            "ticket": "same-ticket", "position_id": "position-1", "symbol": "XAUUSD",
            "direction": "BUY", "entry": "OUT", "volume": 0.01, "price": 2300.0,
            "profit": 0.0, "commission": 0.0, "swap": 0.0, "fee": 0.0,
            "magic": 1, "comment": "test", "time_msc": now_msc,
        }],
    )
    result = bridge_module.record_bridge_heartbeat("default", payload)
    assert result["connected"] is True
    with database.get_connection() as db:
        rows = db.execute(
            "SELECT account_id FROM live_bridge_deals WHERE profile_id=? AND ticket=? ORDER BY account_id",
            ("default", "same-ticket"),
        ).fetchall()
    assert [row["account_id"] for row in rows] == ["account-1", "account-2"]



def test_first_authenticated_heartbeat_pins_exact_mt5_server(tmp_path):
    import uuid
    from app.api.live_routes import BridgeHeartbeatRequest
    from app.db.database import get_connection
    from app.live.accounts import bind_profile_broker, get_profile_broker, initialise_broker_profile_schema
    from app.live.bridge import initialise_live_bridge_schema, record_bridge_heartbeat

    profile_id = "server-pin-" + uuid.uuid4().hex
    initialise_broker_profile_schema()
    initialise_live_bridge_schema()
    try:
        bind_profile_broker(profile_id, "HEADWAY", "server-pin-account")
        payload = BridgeHeartbeatRequest(
            broker="HEADWAY", account_id="server-pin-account", server="Headway-Demo",
            terminal_connected=True, authenticated=True, trading_allowed=True,
            account_trade_mode="DEMO",
        )
        result = record_bridge_heartbeat(profile_id, payload)
        assert result["connected"] is True
        assert get_profile_broker(profile_id)["server_name"] == "Headway-Demo"

        wrong_server = payload.model_copy(update={"server": "Headway-Real"})
        with pytest.raises(ValueError, match="does not match this profile's selected server"):
            record_bridge_heartbeat(profile_id, wrong_server)
        assert get_profile_broker(profile_id)["server_name"] == "Headway-Demo"
    finally:
        with get_connection() as db:
            db.execute("DELETE FROM live_bridge_heartbeats WHERE profile_id=?", (profile_id,))
            db.execute("DELETE FROM live_broker_profiles WHERE profile_id=?", (profile_id,))



def test_rejected_heartbeat_rolls_back_first_server_pin(tmp_path, monkeypatch):
    import json
    import time
    now_msc = int(time.time() * 1_000)
    from app.db import database
    from app.api.live_routes import BridgeHeartbeatRequest
    from app.db.database import get_connection
    from app.live.accounts import bind_profile_broker, get_profile_broker, initialise_broker_profile_schema
    from app.live.bridge import initialise_live_bridge_schema, record_bridge_heartbeat

    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "server-pin-rollback.db")
    initialise_broker_profile_schema()
    initialise_live_bridge_schema()
    profile_id = "server-pin-rollback"
    bind_profile_broker(profile_id, "HEADWAY", "server-pin-account")
    with get_connection() as db:
        db.execute("""INSERT INTO live_bridge_deals (
            profile_id, broker, account_id, server_name, ticket, position_id, symbol,
            time_msc, payload_json, first_seen_at, last_seen_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
            profile_id, "HEADWAY", "another-account", "Headway-Other", "collision-ticket",
            "position-1", "XAUUSD", now_msc, json.dumps({"ticket": "collision-ticket"}),
            "now", "now",
        ))
    payload = BridgeHeartbeatRequest(
        broker="HEADWAY", account_id="server-pin-account", server="Headway-Demo",
        terminal_connected=True, authenticated=True, trading_allowed=True,
        deals=[{
            "ticket": "collision-ticket", "position_id": "position-1", "symbol": "XAUUSD",
            "direction": "BUY", "entry": "OUT", "volume": 0.01, "price": 2300.0,
            "profit": 0.0, "commission": 0.0, "swap": 0.0, "fee": 0.0,
            "magic": 1, "comment": "test", "time_msc": now_msc,
        }],
    )
    result = record_bridge_heartbeat(profile_id, payload)
    assert result["connected"] is True
    assert get_profile_broker(profile_id)["server_name"] == "Headway-Demo"
    with get_connection() as db:
        heartbeat = db.execute(
            "SELECT 1 FROM live_bridge_heartbeats WHERE profile_id=?", (profile_id,)
        ).fetchone()
        deals = db.execute(
            "SELECT account_id,server_name FROM live_bridge_deals WHERE profile_id=? AND ticket=?",
            (profile_id, "collision-ticket"),
        ).fetchall()
    assert heartbeat is not None
    assert {(row["account_id"], row["server_name"]) for row in deals} == {
        ("another-account", "Headway-Other"),
        ("server-pin-account", "Headway-Demo"),
    }



def test_legacy_deal_table_migrates_to_account_server_scoped_identity(tmp_path, monkeypatch):
    from app.db import database
    from app.live.bridge import initialise_live_bridge_schema

    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "legacy-deals.db")
    with database.get_connection() as db:
        db.execute("""CREATE TABLE live_bridge_deals (
            profile_id TEXT NOT NULL,
            broker TEXT NOT NULL,
            account_id TEXT NOT NULL,
            ticket TEXT NOT NULL,
            position_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            time_msc INTEGER NOT NULL,
            payload_json TEXT NOT NULL,
            first_seen_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            server_name TEXT,
            PRIMARY KEY (profile_id, ticket)
        )""")
        db.execute("""INSERT INTO live_bridge_deals (
            profile_id, broker, account_id, ticket, position_id, symbol,
            time_msc, payload_json, first_seen_at, last_seen_at, server_name
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
            "legacy-profile", "HEADWAY", "legacy-account", "legacy-ticket",
            "legacy-position", "EURUSD", 1234, '{"ticket":"legacy-ticket"}',
            "first", "last", None,
        ))

    initialise_live_bridge_schema()

    with database.get_connection() as db:
        columns = db.execute("PRAGMA table_info(live_bridge_deals)").fetchall()
        primary_key = [
            row["name"] for row in sorted(
                (row for row in columns if int(row["pk"] or 0) > 0),
                key=lambda row: int(row["pk"]),
            )
        ]
        row = db.execute(
            """SELECT broker,account_id,server_name,ticket,payload_json
               FROM live_bridge_deals WHERE profile_id=? AND ticket=?""",
            ("legacy-profile", "legacy-ticket"),
        ).fetchone()
    assert primary_key == ["profile_id", "broker", "account_id", "server_name", "ticket"]
    assert row["broker"] == "HEADWAY"
    assert row["account_id"] == "legacy-account"
    assert row["server_name"] == ""
    assert row["ticket"] == "legacy-ticket"
    assert row["payload_json"] == '{"ticket":"legacy-ticket"}'


def test_bridge_persists_rotating_audit_deals_idempotently():
    import time
    import uuid
    from app.api.live_routes import BridgeHeartbeatRequest
    from app.db.database import get_connection
    from app.live.accounts import bind_profile_broker, initialise_broker_profile_schema
    from app.live.bridge import (
        get_bridge_deal_history,
        initialise_live_bridge_schema,
        record_bridge_heartbeat,
    )

    profile_id = "deal-audit-" + uuid.uuid4().hex
    initialise_broker_profile_schema()
    initialise_live_bridge_schema()
    try:
        bind_profile_broker(profile_id, "HEADWAY", "headway-audit-account", server_name="Headway-Demo")
        audit_deal = {
            "ticket": "998877665",
            "position_id": "887766554",
            "symbol": "XAUUSD",
            "direction": "BUY",
            "entry": "IN",
            "volume": 0.03,
            "price": 2325.5,
            "profit": 0.0,
            "commission": -0.9,
            "swap": 0.0,
            "fee": 0.0,
            "magic": 6121101,
            "comment": "KLAUDIT:backfill",
            "time_msc": int(time.time() * 1000) - 60_000,
        }
        payload = BridgeHeartbeatRequest(
            broker="HEADWAY",
            account_id="headway-audit-account",
            server="Headway-Demo",
            terminal_connected=True,
            authenticated=True,
            audit_deals=[audit_deal],
            deal_history_audit_truncated=True,
            deal_history_audit_lookback_hours=2160,
        )

        # A lost terminal checkpoint causes a replay; the account-scoped
        # ticket key must still represent one broker deal, not two.
        record_bridge_heartbeat(profile_id, payload)
        record_bridge_heartbeat(profile_id, payload)

        # The same broker deal can legitimately appear in both independent
        # lanes during overlap. Persist it once rather than rejecting heartbeat.
        overlap_payload = BridgeHeartbeatRequest(
            broker="HEADWAY",
            account_id="headway-audit-account",
            server="Headway-Demo",
            terminal_connected=True,
            authenticated=True,
            deals=[audit_deal],
            audit_deals=[audit_deal],
            deal_history_audit_truncated=True,
            deal_history_audit_lookback_hours=2160,
        )
        record_bridge_heartbeat(profile_id, overlap_payload)
        history = get_bridge_deal_history(profile_id, limit=10)
        assert history["deal_count"] == 1
        assert [deal["ticket"] for deal in history["deals"]] == ["998877665"]
        assert history["deals"][0]["commission"] == -0.9
        assert history["deal_history_audit_truncated"] is True
        assert history["deal_history_audit_lookback_hours"] == 2160

        with get_connection() as db:
            snapshot = db.execute(
                "SELECT instruments_json FROM live_bridge_heartbeats WHERE profile_id=?",
                (profile_id,),
            ).fetchone()
        import json
        stored = json.loads(snapshot["instruments_json"])
        assert stored["deal_history_audit_truncated"] is True
        assert stored["deal_history_audit_lookback_hours"] == 2160
    finally:
        with get_connection() as db:
            db.execute("DELETE FROM live_bridge_deals WHERE profile_id=?", (profile_id,))
            db.execute("DELETE FROM live_bridge_heartbeats WHERE profile_id=?", (profile_id,))
            db.execute("DELETE FROM live_broker_profiles WHERE profile_id=?", (profile_id,))


def test_bridge_deal_history_orders_equal_timestamps_by_ticket(tmp_path, monkeypatch):
    import json
    from app.db import database
    from app.live import bridge as bridge_module

    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "deal-order.db")
    bridge_module.initialise_live_bridge_schema()
    monkeypatch.setattr(bridge_module, "get_bridge_status", lambda profile_id: {
        "status": "CONNECTED", "connected": True, "broker": "HEADWAY",
        "account_id": "account-1", "server": "Headway-Demo", "deal_count": 3,
        "deal_history_truncated": False, "deal_history_audit_truncated": False,
        "deal_history_audit_lookback_hours": 2160,
    })
    with database.get_connection() as db:
        for ticket in ("deal-3", "deal-1", "deal-2"):
            deal = {"ticket": ticket, "time_msc": 5000}
            db.execute("""INSERT INTO live_bridge_deals (
                profile_id, broker, account_id, server_name, ticket, position_id, symbol,
                time_msc, payload_json, first_seen_at, last_seen_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
                "default", "HEADWAY", "account-1", "Headway-Demo", ticket,
                "position-1", "XAUUSD", 5000, json.dumps(deal), "now", "now",
            ))

    result = bridge_module.get_bridge_deal_history("default", limit=10)
    assert [deal["ticket"] for deal in result["deals"]] == [
        "deal-1", "deal-2", "deal-3",
    ]



def test_recovery_requirements_follow_quick_owner_when_long_is_not_required():
    from app.api.live_routes import recovery_owner_requirements

    result = recovery_owner_requirements(
        long_required=False, quick_ready=False, long_ready=True,
    )
    assert result == {
        "active_strategy_owner": "QUICK",
        "active_owner_reconciliation_ready": False,
        "quick_reconciliation_required": True,
        "long_reconciliation_required": False,
    }


def test_recovery_requirements_follow_long_owner_when_long_positions_remain():
    from app.api.live_routes import recovery_owner_requirements

    result = recovery_owner_requirements(
        long_required=True, quick_ready=False, long_ready=True,
    )
    assert result == {
        "active_strategy_owner": "LONG",
        "active_owner_reconciliation_ready": False,
        "quick_reconciliation_required": True,
        "long_reconciliation_required": True,
    }


def test_recovery_requirements_keep_long_gate_when_strategy_is_disabled_but_owns_positions():
    from app.api.live_routes import recovery_owner_requirements

    # Ownership, not the activation toggle alone, determines whether the
    # Long ledger must be reconciled before recovery.
    result = recovery_owner_requirements(
        long_required=True, quick_ready=True, long_ready=False,
    )
    assert result["active_strategy_owner"] == "LONG"
    assert result["active_owner_reconciliation_ready"] is False


def test_heartbeat_accepts_mt5_session_without_any_quote_snapshot():
    from app.api.live_routes import BridgeHeartbeatRequest
    payload = BridgeHeartbeatRequest(
        broker="HEADWAY",
        account_id="session-only-demo",
        terminal_connected=True,
        authenticated=True,
        server="Headway-Demo",
        market_sessions=[{
            "symbol": "EURUSD",
            "broker_symbol": "EURUSD",
            "schedule_known": True,
            "session_open": False,
            "server_time_msc": 1797249600000,
            "schedule_source": "MT5_SYMBOL_SESSIONS",
        }],
    )
    assert payload.instruments == []
    assert payload.market_sessions[0].session_open is False


def test_heartbeat_rejects_session_claim_from_disconnected_terminal():
    from pydantic import ValidationError
    from app.api.live_routes import BridgeHeartbeatRequest
    with pytest.raises(ValidationError, match="Disconnected or unauthenticated"):
        BridgeHeartbeatRequest(
            broker="HEADWAY",
            account_id="session-only-demo",
            terminal_connected=False,
            authenticated=False,
            server="Headway-Demo",
            market_sessions=[{
                "symbol": "EURUSD",
                "broker_symbol": "EURUSD",
                "schedule_known": True,
                "session_open": False,
                "server_time_msc": 1797249600000,
            }],
        )


def test_bridge_heartbeat_accepts_terminal_instance_identity():
    from app.api.live_routes import BridgeHeartbeatRequest

    payload = BridgeHeartbeatRequest(
        broker="HEADWAY", account_id="account-identity-test",
        terminal_id="mt5-terminal-instance-identity",
        terminal_connected=True, authenticated=True, server="Headway-Demo",
    )
    assert payload.terminal_id == "mt5-terminal-instance-identity"


def test_bridge_accepts_current_and_historical_m5_batches_for_both_symbols():
    from app.api.live_routes import BridgeHeartbeatRequest
    from pydantic import ValidationError

    def batch(symbol, timeframe, start):
        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "candles": [
                {"timestamp": start + index * 60, "open": 1.1, "high": 1.101,
                 "low": 1.099, "close": 1.1, "volume": 10}
                for index in range(30)
            ],
        }

    batches = []
    for symbol_index, symbol in enumerate(("EURUSD", "XAUUSD")):
        base = 1_800_000_000 + symbol_index * 100_000
        for timeframe_index, timeframe in enumerate(("M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1")):
            batches.append(batch(symbol, timeframe, base + timeframe_index * 10_000))
        batches.append(batch(symbol, "M5", base - 10_000))

    payload = BridgeHeartbeatRequest(
        broker="HEADWAY", account_id="headway-account",
        terminal_connected=True, authenticated=True, candle_batches=batches,
    )
    assert len(payload.candle_batches) == 18

    overlapping = list(batches)
    overlapping[-1] = batch("XAUUSD", "M5", 1_800_100_000 + 10_000)
    with pytest.raises(ValidationError, match="must not overlap"):
        BridgeHeartbeatRequest(
            broker="HEADWAY", account_id="headway-account",
            terminal_connected=True, authenticated=True, candle_batches=overlapping,
        )


def test_bridge_persists_real_quick_and_long_ea_capabilities():
    import uuid
    from app.api.live_routes import BridgeHeartbeatRequest
    from app.db.database import get_connection
    from app.live.accounts import bind_profile_broker, initialise_broker_profile_schema
    from app.live.bridge import (
        get_bridge_status, initialise_live_bridge_schema, record_bridge_heartbeat,
    )

    profile_id = "real-capabilities-" + uuid.uuid4().hex
    initialise_broker_profile_schema()
    initialise_live_bridge_schema()
    try:
        bind_profile_broker(
            profile_id, "HEADWAY", "headway-real-capability-account",
            server_name="Headway-Live", account_trade_mode="REAL",
        )
        payload = BridgeHeartbeatRequest(
            broker="HEADWAY", account_id="headway-real-capability-account",
            terminal_connected=True, authenticated=True, trading_allowed=True,
            account_trade_mode="REAL", server="Headway-Live",
            broker_entry_armed=True, live_entry_capable=True, live_long_entry_capable=True,
        )
        result = record_bridge_heartbeat(profile_id, payload)
        status = get_bridge_status(profile_id)
        assert result["account_trade_mode"] == "REAL"
        assert status["account_trade_mode"] == "REAL"
        assert status["live_entry_switch_reported"] is True
        assert status["live_long_entry_switch_reported"] is True
        assert status["broker_entry_armed"] is True
        assert status["live_entry_capable"] is True
        assert status["live_long_entry_capable"] is True
        assert result["order_submission_enabled"] is True
    finally:
        with get_connection() as db:
            db.execute("DELETE FROM live_bridge_heartbeats WHERE profile_id = ?", (profile_id,))
            db.execute("DELETE FROM live_broker_profiles WHERE profile_id = ?", (profile_id,))


def test_authenticated_quote_tick_updates_live_bridge_quote_without_heartbeat():
    import time
    import uuid
    from app.api.live_routes import BridgeHeartbeatRequest, BridgeQuoteTickRequest
    from app.db.database import get_connection
    from app.live.accounts import bind_profile_broker, initialise_broker_profile_schema
    from app.live.bridge import (
        get_bridge_status, initialise_live_bridge_schema,
        record_bridge_heartbeat, record_bridge_quote_tick,
    )

    profile_id = "quote-test-" + uuid.uuid4().hex
    terminal_id = "terminal-instance-quote-test"
    initialise_broker_profile_schema()
    initialise_live_bridge_schema()
    try:
        bind_profile_broker(
            profile_id, "HEADWAY", "quote-account-001",
            server_name="Headway-Demo", terminal_id=terminal_id,
            account_trade_mode="DEMO",
        )
        now_ms = int(time.time() * 1000)
        heartbeat = BridgeHeartbeatRequest(
            broker="HEADWAY", account_id="quote-account-001",
            terminal_id=terminal_id, terminal_connected=True, authenticated=True,
            trading_allowed=True, account_currency="USD", balance=100.0,
            equity=100.0, leverage=100, used_margin=0.0, free_margin=100.0,
            server="Headway-Demo", account_trade_mode="DEMO",
            instruments=[{
                "symbol": "XAUUSD", "broker_symbol": "XAUUSD",
                "bid": 2300.0, "ask": 2300.2, "tick_time_msc": now_ms,
                "digits": 2, "point": 0.01, "trade_tick_size": 0.01,
                "trade_tick_value": 1.0, "volume_min": 0.01,
                "volume_max": 100.0, "volume_step": 0.01,
                "trade_mode": 4, "visible": True,
            }],
            positions=[], positions_truncated=False,
        )
        record_bridge_heartbeat(profile_id, heartbeat)
        quote = BridgeQuoteTickRequest(
            broker="HEADWAY", account_id="quote-account-001",
            terminal_id=terminal_id, server_name="Headway-Demo",
            symbol="XAUUSD", broker_symbol="XAUUSD",
            bid=2301.0, ask=2301.1, tick_time_msc=now_ms + 1,
            m1_candle_time_msc=now_ms - 1000,
            m1_open=2300.5, m1_high=2301.1,
            m1_low=2300.4, m1_close=2301.0,
        )
        updated = record_bridge_quote_tick(profile_id, quote)
        instrument = next(x for x in updated["instruments"] if x["symbol"] == "XAUUSD")
        assert instrument["bid"] == 2301.0
        assert instrument["ask"] == 2301.1
        assert instrument["tick_time_msc"] == now_ms + 1
        assert instrument["current_m1_candle"] == {
            "timestamp_msc": now_ms - 1000,
            "open": 2300.5, "high": 2301.1,
            "low": 2300.4, "close": 2301.0,
        }
        assert instrument["quote_usable"] is True

        older = quote.model_copy(update={
            "bid": 2299.0, "ask": 2299.1, "tick_time_msc": now_ms,
        })
        unchanged = record_bridge_quote_tick(profile_id, older)
        instrument = next(x for x in unchanged["instruments"] if x["symbol"] == "XAUUSD")
        assert instrument["bid"] == 2301.0
        assert instrument["tick_time_msc"] == now_ms + 1

        wrong_terminal = quote.model_copy(update={"terminal_id": "b" * 32})
        with pytest.raises(ValueError, match="identity"):
            record_bridge_quote_tick(profile_id, wrong_terminal)
    finally:
        with get_connection() as db:
            db.execute("DELETE FROM live_bridge_quote_ticks WHERE profile_id=?", (profile_id,))
            db.execute("DELETE FROM live_bridge_deals WHERE profile_id=?", (profile_id,))
            db.execute("DELETE FROM live_bridge_heartbeats WHERE profile_id=?", (profile_id,))
            db.execute("DELETE FROM live_broker_profiles WHERE profile_id=?", (profile_id,))

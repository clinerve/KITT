import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from app.live import execution_commands as commands

@pytest.fixture(autouse=True)
def enable_queue_pipeline_for_lifecycle_tests(monkeypatch):
    # Exercise queue sizing, ownership, reconciliation and acknowledgements.
    # The independent validation-gate tests assert that delivery is OFF by default.
    monkeypatch.setattr(commands, "BROKER_COMMANDS_ENABLED", True)
    monkeypatch.setattr(
        "app.services.quick_session_ownership.BROKER_COMMANDS_ENABLED", True
    )



@pytest.fixture
def command_db(tmp_path, monkeypatch):
    monkeypatch.setattr(
        commands, "assess_market_entry_readiness",
        lambda symbol, bridge, **kwargs: {"ready": True, "policy": {"resume_blockers": []}},
    )
    path = tmp_path / "commands.sqlite3"

    def connection():
        db = sqlite3.connect(path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    monkeypatch.setattr(commands, "get_connection", connection)
    with connection() as db:
        db.execute("""
            CREATE TABLE live_bridge_signals (
                signal_id TEXT PRIMARY KEY, profile_id TEXT, owner_strategy TEXT DEFAULT 'QUICK',
                broker TEXT, account_id TEXT, setup_id TEXT, risk_assessment_json TEXT,
                symbol TEXT, direction TEXT,
                entry_price REAL, stop_loss REAL, target_1 REAL, state TEXT, expires_at TEXT,
                created_at TEXT
            )
        """)
        db.execute("""
            INSERT INTO live_bridge_signals (
                signal_id,profile_id,owner_strategy,broker,account_id,setup_id,
                risk_assessment_json,symbol,direction,entry_price,stop_loss,target_1,
                state,expires_at,created_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            "signal-a", "profile-a", "QUICK", "HEADWAY", "12345", "setup-a",
            json.dumps({"atr": 0.001}), "EURUSD", "BUY", 1.1000, 1.0990,
            1.1020, "ACKNOWLEDGED",
            (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(),
            datetime.now(timezone.utc).isoformat(),
        ))
    commands.initialise_execution_command_schema()
    return connection


@pytest.fixture
def demo_account(monkeypatch):
    monkeypatch.setattr(
        commands, "assess_market_entry_readiness",
        lambda symbol, bridge, **kwargs: {"ready": True, "policy": {"resume_blockers": []}},
    )
    monkeypatch.setattr(
        commands, "get_profile_broker",
        lambda profile_id: {
            "broker": "HEADWAY", "account_id": "12345", "server_name": "Headway-Demo",
        },
    )
    monkeypatch.setattr(
        commands, "get_bridge_status",
        lambda profile_id: {
            "connected": True, "authenticated": True, "trading_allowed": True,
            "account_snapshot_usable": True, "positions_truncated": False,
            "positions_snapshot_present": True, "positions": [],
            "deal_history_truncated": False,
            "deal_history_audit_truncated": False,
            "deal_history_audit_lookback_hours": 2160,
            "broker": "HEADWAY", "account_id": "12345",
            "server": "Headway-Demo", "account_trade_mode": "DEMO",
            "demo_entry_armed": True,
            "last_seen_at": datetime.now(timezone.utc).isoformat(),
            "balance": 10000.0, "equity": 10000.0, "free_margin": 5000.0,
            "instruments": [{
                "symbol": "EURUSD", "quote_usable": True, "bid": 1.0999, "ask": 1.1001,
                "trade_tick_size": 0.00001, "trade_tick_value": 1.0,
                "trade_tick_value_loss": 1.0, "volume_min": 0.01,
                "volume_max": 100.0, "volume_step": 0.01,
                "margin_per_lot_buy": 1000.0, "margin_per_lot_sell": 1000.0,
            }],
        },
    )
    monkeypatch.setattr(
        commands, "get_bridge_deal_history",
        lambda profile_id, limit=500, **kwargs: {
            "connected": True, "deals": [], "deal_count": 0,
            "deal_history_truncated": False,
            "deal_history_audit_truncated": False,
            "deal_history_audit_lookback_hours": 2160,
        },
    )
    monkeypatch.setattr(
        commands, "get_setup_lifecycle",
        lambda setup_id: {"status": "ACTIVE"},
    )




def test_long_queue_uses_independent_owner_and_is_idempotent(command_db, demo_account, monkeypatch):
    from app.services import long_trading_ownership as long_owner

    ownership = {
        "profile_id": "profile-a", "broker": "HEADWAY",
        "broker_account_id": "12345", "server_name": "Headway-Demo",
        "magic_number": 7654321, "comment_tag": "KL0123456789",
    }
    limits = {
        "risk_percent": 0.25, "max_positions": 3,
        "max_total_risk_percent": 1.0,
    }
    monkeypatch.setattr(long_owner, "get_long_trading_ownership", lambda profile_id: ownership)
    monkeypatch.setattr(long_owner, "read_long_trading_activation", lambda profile_id: {"enabled": True, "account_mode": "DEMO"})
    monkeypatch.setattr(long_owner, "read_long_trading_risk_limits", lambda profile_id: limits)
    monkeypatch.setattr(long_owner, "identify_long_positions", lambda profile_id, snapshot: {
        "ownership": ownership, "owned_positions": [], "owned_position_count": 0,
        "ownership_verified": True,
    })
    with command_db() as db:
        db.execute("UPDATE live_bridge_signals SET owner_strategy='LONG' WHERE signal_id='signal-a'")
    command = commands.queue_long_trading_entry("profile-a", "signal-a")
    assert command["owner_strategy"] == "LONG"
    assert command["long_account_id"] == ownership["comment_tag"]
    assert command["quick_session_id"] is None
    assert command["position_magic"] == ownership["magic_number"]
    assert command["position_comment"].startswith(ownership["comment_tag"] + ":")
    retry = commands.queue_long_trading_entry("profile-a", "signal-a")
    assert retry["command_id"] == command["command_id"]
    assert retry["owner_strategy"] == "LONG"

    delivered = commands.poll_demo_execution_commands(
        "profile-a", terminal_id="terminal-long"
    )
    assert delivered["count"] == 1
    wire_command = delivered["commands"][0]
    assert wire_command["command_id"] == command["command_id"]
    assert wire_command["owner_strategy"] == "LONG"
    assert wire_command["long_account_id"] == ownership["comment_tag"]

    acknowledged = commands.acknowledge_demo_execution_command(
        "profile-a", command["command_id"], terminal_id="terminal-long",
        outcome="EXECUTED", terminal_ticket="deal-91001",
        fill_price=1.1001, filled_volume=command["volume"], retcode=10009,
    )
    assert acknowledged["state"] == "EXECUTED"
    assert commands.poll_demo_execution_commands(
        "profile-a", terminal_id="terminal-long"
    )["count"] == 0



def test_recovery_status_reports_unresolved_commands_until_broker_reconciliation(command_db, demo_account):
    command = commands.poll_demo_execution_commands(
        "profile-a", terminal_id="terminal-a",
    )["commands"][0]
    pending = commands.get_execution_command_reconciliation_status(
        "profile-a", broker="HEADWAY", account_id="12345",
        server_name="Headway-Demo",
    )
    assert pending["status"] == "pending"
    assert pending["unresolved_count"] == 1
    assert pending["by_command_type"]["OPEN"] == 1

    commands.acknowledge_demo_execution_command(
        "profile-a", command["command_id"], terminal_id="terminal-a",
        outcome="EXECUTED", terminal_ticket="91001",
        fill_price=1.1001, filled_volume=command["volume"],
    )
    clear = commands.get_execution_command_reconciliation_status(
        "profile-a", broker="HEADWAY", account_id="12345",
        server_name="Headway-Demo",
    )
    assert clear["status"] == "clear"
    assert clear["unresolved_count"] == 0


def test_execution_schema_persists_distinct_strategy_ownership_columns(command_db):
    with command_db() as db:
        columns = {row["name"] for row in db.execute("PRAGMA table_info(mt5_execution_commands)")}
    assert {"owner_strategy", "long_account_id", "quick_session_id", "position_identifier"}.issubset(columns)



def test_generic_demo_execution_poller_never_claims_long_owned_signal(command_db, demo_account):
    with command_db() as db:
        db.execute(
            "UPDATE live_bridge_signals SET owner_strategy='LONG' WHERE signal_id='signal-a'"
        )
    result = commands.poll_demo_execution_commands("profile-a", terminal_id="terminal-a")
    assert result["count"] == 0
    with command_db() as db:
        count = db.execute("SELECT COUNT(*) FROM mt5_execution_commands").fetchone()[0]
    assert count == 0


def test_demo_execution_queue_risk_sizes_and_redelivers_idempotently(command_db, demo_account):
    result = commands.poll_demo_execution_commands("profile-a", terminal_id="terminal-a")
    assert result["count"] == 1
    command = result["commands"][0]
    # BUY risk is measured from the executable Ask, not the planned signal entry.
    assert command["volume"] == pytest.approx(0.22)
    assert command["risk_percent"] == pytest.approx(0.25)
    assert command["risk_cash"] == pytest.approx(25.0)
    assert command["stop_loss"] == pytest.approx(1.0990)
    assert command["take_profit"] == pytest.approx(1.1020)

    retry = commands.poll_demo_execution_commands("profile-a", terminal_id="terminal-a")
    assert retry["count"] == 1
    assert retry["commands"][0]["command_id"] == command["command_id"]
    with command_db() as db:
        row = db.execute(
            "SELECT state, delivery_count FROM mt5_execution_commands WHERE command_id=?",
            (command["command_id"],),
        ).fetchone()
    assert row["state"] == "DELIVERED"
    assert row["delivery_count"] == 2


def test_live_terminal_cannot_poll_demo_execution_commands(command_db, demo_account, monkeypatch):
    original = commands.get_bridge_status
    monkeypatch.setattr(
        commands, "get_bridge_status",
        lambda profile_id: {**original(profile_id), "server": "Headway-Live", "account_trade_mode": "REAL"},
    )
    with pytest.raises(ValueError, match="Real-account execution is disabled"):
        commands.poll_demo_execution_commands("profile-a", terminal_id="terminal-live")

def test_demo_execution_rejects_risk_below_broker_minimum(command_db, demo_account, monkeypatch):
    original = commands.get_bridge_status
    monkeypatch.setattr(
        commands, "get_bridge_status",
        lambda profile_id: {
            **original(profile_id),
            "equity": 10.0,
            "instruments": [{
                **original(profile_id)["instruments"][0],
                "volume_min": 0.10,
            }],
        },
    )
    result = commands.poll_demo_execution_commands("profile-a", terminal_id="terminal-a")
    assert result["count"] == 0
    with command_db() as db:
        count = db.execute("SELECT COUNT(*) FROM mt5_execution_commands").fetchone()[0]
    assert count == 0


def test_execution_acknowledgement_is_idempotent_and_requires_fill_evidence(command_db, demo_account):
    command = commands.poll_demo_execution_commands("profile-a", terminal_id="terminal-a")["commands"][0]
    first = commands.acknowledge_demo_execution_command(
        "profile-a", command["command_id"], terminal_id="terminal-a", outcome="EXECUTED",
        terminal_ticket="90001", fill_price=1.1001, filled_volume=0.25,
        retcode=10009,
    )
    assert first["state"] == "EXECUTED"
    retry = commands.acknowledge_demo_execution_command(
        "profile-a", command["command_id"], terminal_id="terminal-a", outcome="EXECUTED",
        terminal_ticket="90001", fill_price=1.1001, filled_volume=0.25,
        retcode=10009,
    )
    assert retry["idempotent"] is True


def test_execution_acknowledgement_rejects_missing_fill_evidence(command_db, demo_account):
    command = commands.poll_demo_execution_commands("profile-a", terminal_id="terminal-a")["commands"][0]
    with pytest.raises(ValueError, match="broker ticket"):
        commands.acknowledge_demo_execution_command(
            "profile-a", command["command_id"], terminal_id="terminal-a", outcome="EXECUTED",
        )


def test_demo_execution_command_is_leased_to_first_terminal(command_db, demo_account):
    first = commands.poll_demo_execution_commands("profile-a", terminal_id="terminal-a")
    assert first["count"] == 1
    second = commands.poll_demo_execution_commands("profile-a", terminal_id="terminal-b")
    assert second["count"] == 0
    command_id = first["commands"][0]["command_id"]
    with pytest.raises(ValueError, match="leased to a different"):
        commands.acknowledge_demo_execution_command(
            "profile-a", command_id, terminal_id="terminal-b", outcome="UNKNOWN",
            reason="wrong terminal",
        )


def test_uncertain_demo_execution_is_reconciled_from_broker_deal_history(command_db, demo_account):
    command = commands.poll_demo_execution_commands("profile-a", terminal_id="terminal-a")["commands"][0]
    commands.acknowledge_demo_execution_command(
        "profile-a", command["command_id"], terminal_id="terminal-a",
        outcome="UNKNOWN", reason="OrderSend response was lost",
    )
    result = commands.reconcile_demo_execution_commands(
        "profile-a", broker="HEADWAY", account_id="12345",
        server_name="Headway-Demo", positions=[],
        deals=[{
            "ticket": "deal-90001", "comment": "KITT:" + command["command_id"][:16],
            "entry": "IN", "price": 1.10012, "volume": 0.25,
        }],
    )
    assert result == {"matched": 1, "updated": 1}
    with command_db() as db:
        row = db.execute(
            "SELECT state, terminal_ticket, fill_price, filled_volume FROM mt5_execution_commands WHERE command_id=?",
            (command["command_id"],),
        ).fetchone()
    assert row["state"] == "EXECUTED"
    assert row["terminal_ticket"] == "deal-90001"
    assert row["fill_price"] == pytest.approx(1.10012)
    assert row["filled_volume"] == pytest.approx(0.25)


def test_execution_reconciliation_ignores_live_or_wrong_server_evidence(command_db, demo_account):
    command = commands.poll_demo_execution_commands("profile-a", terminal_id="terminal-a")["commands"][0]
    live = commands.reconcile_demo_execution_commands(
        "profile-a", broker="HEADWAY", account_id="12345",
        server_name="Headway-Live", positions=[],
        deals=[{
            "ticket": "deal-90002", "comment": "KITT:" + command["command_id"][:16],
            "entry": "IN", "price": 1.10012, "volume": 0.25,
        }],
    )
    assert live == {"matched": 0, "updated": 0}


def test_demo_position_management_queues_tightening_stop_and_partial_close(command_db, demo_account, monkeypatch):
    original = commands.get_bridge_status
    monkeypatch.setattr(commands, "get_bridge_status", lambda profile_id: {
        **original(profile_id),
        "positions": [{
            "ticket": "90001", "position_id": "90001", "symbol": "EURUSD", "direction": "BUY",
            "volume": 0.25, "price_open": 1.1000, "price_current": 1.1010,
            "stop_loss": 1.0990, "take_profit": 1.1030, "magic": 123456, "comment": "KITT:abcdef0123456789",
        }],
    })
    modified = commands.queue_demo_position_management(
        "profile-a", action="MODIFY", position_ticket="90001", stop_loss=1.1005,
    )
    assert modified["command_type"] == "MODIFY"
    assert modified["state"] == "QUEUED"
    closed = commands.queue_demo_position_management(
        "profile-a", action="CLOSE", position_ticket="90001", close_volume=0.10,
    )
    assert closed["command_type"] == "CLOSE"
    assert closed["requested_volume"] == pytest.approx(0.10)
    delivered = commands.poll_demo_execution_commands("profile-a", terminal_id="terminal-a", limit=5)
    by_type = {item["command_type"]: item for item in delivered["commands"]}
    assert delivered["commands"][0]["command_type"] == "MODIFY"
    assert by_type["MODIFY"]["position_ticket"] == "90001"
    assert by_type["CLOSE"]["close_volume"] == pytest.approx(0.10)


def test_demo_position_management_refuses_looser_stop_and_oversized_close(command_db, demo_account, monkeypatch):
    original = commands.get_bridge_status
    monkeypatch.setattr(commands, "get_bridge_status", lambda profile_id: {
        **original(profile_id),
        "positions": [{
            "ticket": "90001", "position_id": "90001", "symbol": "EURUSD", "direction": "BUY",
            "volume": 0.25, "price_open": 1.1000, "price_current": 1.1010,
            "stop_loss": 1.1000, "take_profit": 1.1030, "magic": 123456, "comment": "KITT:abcdef0123456789",
        }],
    })
    with pytest.raises(ValueError, match="tighten protection"):
        commands.queue_demo_position_management(
            "profile-a", action="MODIFY", position_ticket="90001", stop_loss=1.0995,
        )
    with pytest.raises(ValueError, match="within the current position"):
        commands.queue_demo_position_management(
            "profile-a", action="CLOSE", position_ticket="90001", close_volume=0.30,
        )


def test_uncertain_demo_stop_modification_reconciles_from_position_snapshot(command_db, demo_account, monkeypatch):
    original = commands.get_bridge_status
    position = {
        "ticket": "90001", "position_id": "90001", "symbol": "EURUSD", "direction": "BUY",
        "volume": 0.25, "price_open": 1.1000, "price_current": 1.1010,
        "stop_loss": 1.0990, "take_profit": 1.1030, "magic": 123456, "comment": "KITT:abcdef0123456789",
    }
    monkeypatch.setattr(commands, "get_bridge_status", lambda profile_id: {
        **original(profile_id), "positions": [position],
    })
    command = commands.queue_demo_position_management(
        "profile-a", action="MODIFY", position_ticket="90001", stop_loss=1.1005,
    )
    commands.poll_demo_execution_commands("profile-a", terminal_id="terminal-a", limit=5)
    commands.acknowledge_demo_execution_command(
        "profile-a", command["command_id"], terminal_id="terminal-a",
        outcome="UNKNOWN", reason="management response lost",
    )
    result = commands.reconcile_demo_execution_commands(
        "profile-a", broker="HEADWAY", account_id="12345",
        server_name="Headway-Demo",
        positions=[{**position, "stop_loss": 1.1005}], deals=[],
    )
    assert result == {"matched": 1, "updated": 1}


def test_uncertain_demo_partial_close_reconciles_from_management_deal(command_db, demo_account):
    command = commands.poll_demo_execution_commands("profile-a", terminal_id="terminal-a")["commands"][0]
    commands.acknowledge_demo_execution_command(
        "profile-a", command["command_id"], terminal_id="terminal-a",
        outcome="UNKNOWN", reason="open order response lost",
    )
    close_id = "abcdef0123456789abcdef0123456789"
    with command_db() as db:
        db.execute(
            "INSERT INTO mt5_execution_commands (command_id,profile_id,signal_id,broker,account_id,server_name,command_type,position_ticket,close_volume,position_magic,position_comment,symbol,direction,volume,entry_price,max_entry_deviation,stop_loss,take_profit,risk_percent,risk_cash,estimated_margin,state,expires_at,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (close_id,"profile-a","position:90001:"+close_id,"HEADWAY","12345","Headway-Demo","CLOSE","90001",0.10,123456,"KITT:abcdef0123456789","EURUSD","BUY",0.10,1.1010,0,1.0990,1.1030,0,0,0,"UNKNOWN",(datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat(),datetime.now(timezone.utc).isoformat(),datetime.now(timezone.utc).isoformat()),
        )
    result = commands.reconcile_demo_execution_commands(
        "profile-a", broker="HEADWAY", account_id="12345",
        server_name="Headway-Demo", positions=[],
        deals=[{
            "ticket": "deal-close-1", "position_id": "90001", "comment": "KITT-MGMT:" + close_id[:12],
            "entry": "OUT", "price": 1.1012, "volume": 0.10, "magic": 123456,
        }],
    )
    assert result == {"matched": 1, "updated": 1}


def test_session_owned_position_management_preserves_exact_magic_and_comment(command_db, demo_account, monkeypatch):
    original = commands.get_bridge_status
    session_position = {
        "ticket": "90002", "position_id": "90002", "symbol": "EURUSD", "direction": "BUY",
        "volume": 0.20, "price_open": 1.1000, "price_current": 1.1010,
        "stop_loss": 1.0990, "take_profit": 1.1030,
        "magic": 87654321, "comment": "KQABCDEF0123",
    }
    monkeypatch.setattr(commands, "get_bridge_status", lambda profile_id: {
        **original(profile_id), "positions": [session_position],
    })
    queued = commands.queue_demo_position_management(
        "profile-a", action="CLOSE", position_ticket="90002",
        close_volume=0.20, owner_magic=87654321,
        owner_comment="KQABCDEF0123",
    )
    assert queued["state"] == "QUEUED"
    delivered = commands.poll_demo_execution_commands(
        "profile-a", terminal_id="terminal-a", limit=5,
    )
    command = next(x for x in delivered["commands"] if x["command_id"] == queued["command_id"])
    assert command["position_magic"] == 87654321
    assert command["position_comment"] == "KQABCDEF0123"


def test_session_owned_position_management_rejects_identity_mismatch(command_db, demo_account, monkeypatch):
    original = commands.get_bridge_status
    monkeypatch.setattr(commands, "get_bridge_status", lambda profile_id: {
        **original(profile_id),
        "positions": [{
            "ticket": "90003", "position_id": "90003", "symbol": "EURUSD", "direction": "BUY",
            "volume": 0.20, "price_open": 1.1000, "price_current": 1.1010,
            "stop_loss": 1.0990, "take_profit": 1.1030,
            "magic": 87654321, "comment": "KQABCDEF0123",
        }],
    })
    with pytest.raises(ValueError, match="immutable session ownership"):
        commands.queue_demo_position_management(
            "profile-a", action="CLOSE", position_ticket="90003",
            close_volume=0.20, owner_magic=87654322,
            owner_comment="KQABCDEF0123",
        )


def _configure_live_terminal(monkeypatch):
    monkeypatch.setattr(commands, "get_profile_broker", lambda profile_id: {
        "broker":"HEADWAY","account_id":"12345","server_name":"Headway-Live",
    })
    monkeypatch.setattr(commands, "get_bridge_status", lambda profile_id: {
        "connected":True,"authenticated":True,"trading_allowed":True,
        "account_snapshot_usable":True,"account_trade_mode":"REAL",
        "broker":"HEADWAY","account_id":"12345","server":"Headway-Live",
        "equity":10000.0,"free_margin":5000.0,"positions":[],
        "instruments":[{
            "symbol":"EURUSD","quote_usable":True,"bid":1.0999,"ask":1.1001,
            "trade_tick_size":0.00001,"trade_tick_value":1.0,
            "trade_tick_value_loss":1.0,"volume_min":0.01,
            "volume_max":100.0,"volume_step":0.01,
            "margin_per_lot_buy":1000.0,"margin_per_lot_sell":1000.0,
        }],
    })


def test_live_quick_permission_requires_explicit_arm_and_is_account_bound(command_db, monkeypatch):
    _configure_live_terminal(monkeypatch)
    assert commands.read_live_quick_execution_permission("profile-a")["armed"] is False
    with pytest.raises(ValueError, match="Real-account execution is disabled"):
        commands.arm_live_quick_execution("profile-a", risk_percent=0.20)
    assert commands.read_live_quick_execution_permission("profile-a")["armed"] is False

def test_live_quick_permission_rejects_demo_or_unverified_terminals(command_db, demo_account, monkeypatch):
    original = commands.get_bridge_status
    monkeypatch.setattr(commands, "get_bridge_status", lambda profile_id: {
        **original(profile_id), "account_trade_mode": "DEMO",
    })
    with pytest.raises(ValueError, match="Real-account execution is disabled"):
        commands.arm_live_quick_execution("profile-a", risk_percent=0.10)

def test_live_execution_poll_is_blocked_until_live_quick_is_armed(command_db, monkeypatch):
    _configure_live_terminal(monkeypatch)
    with pytest.raises(ValueError, match="Real-account execution is disabled"):
        commands.poll_demo_execution_commands("profile-a", terminal_id="terminal-live")
    with pytest.raises(ValueError, match="Real-account execution is disabled"):
        commands.arm_live_quick_execution("profile-a", risk_percent=0.15)

def test_live_permission_is_invalidated_when_broker_server_changes(command_db, monkeypatch):
    _configure_live_terminal(monkeypatch)
    assert commands.read_live_quick_execution_permission("profile-a")["armed"] is False
    monkeypatch.setattr(commands, "get_profile_broker", lambda profile_id: {
        "broker": "HEADWAY", "account_id": "12345", "server_name": "Headway-Live-2",
    })
    with pytest.raises(ValueError, match="Real-account execution is disabled"):
        commands.poll_demo_execution_commands("profile-a", terminal_id="terminal-live")

def _prepare_quick_entry(monkeypatch, *, live=False):
    from app.services import quick_session_ownership, quick_trading

    now = datetime.now(timezone.utc)
    session = {
        "id": "quick-session-1", "status": "RUNNING",
        "execution_mode": "BROKER_MONITOR_ONLY",
        "deadline_at": (now + timedelta(minutes=20)).isoformat(),
    }
    ownership = {
        "session_id": "quick-session-1", "profile_id": "profile-a",
        "broker": "HEADWAY", "broker_account_id": "12345",
        "server_name": "Headway-Live" if live else "Headway-Demo",
        "magic_number": 987654321, "comment_tag": "KQABCDEF1234",
    }
    original_bridge = commands.get_bridge_status
    bridge = original_bridge("profile-a")
    bridge.update({
        "profile_id": "profile-a",
        "account_trade_mode": "REAL" if live else "DEMO",
        "server": ownership["server_name"],
    })
    monkeypatch.setattr(commands, "get_profile_broker", lambda profile_id: {
        "profile_id": "profile-a", "broker": "HEADWAY", "account_id": "12345",
        "server_name": ownership["server_name"],
    })
    monkeypatch.setattr(commands, "get_bridge_status", lambda profile_id: bridge)
    monkeypatch.setattr(quick_trading, "get_quick_session", lambda session_id: session)
    monkeypatch.setattr(quick_session_ownership, "get_quick_session_ownership", lambda session_id: ownership)
    monkeypatch.setattr(quick_session_ownership, "identify_session_positions", lambda session_id, snapshot: {
        "owned_positions": [], "owned_position_count": 0,
    })
    monkeypatch.setattr(quick_session_ownership, "reconcile_quick_session_pnl", lambda session_id: {
        "session": session, "net_session_pnl": 0.0,
    })
    return session, ownership, bridge


def test_quick_entry_is_session_tagged_and_delivered_on_demo(command_db, demo_account, monkeypatch):
    session, owner, bridge = _prepare_quick_entry(monkeypatch)
    command = commands.queue_quick_session_entry("profile-a", session["id"], "signal-a")
    assert command["state"] == "QUEUED"
    assert command["quick_session_id"] == session["id"]
    assert command["position_magic"] == owner["magic_number"]
    assert command["position_comment"].startswith(owner["comment_tag"] + ":")
    delivered = commands.poll_demo_execution_commands("profile-a", terminal_id="terminal-demo")
    assert delivered["count"] == 1
    assert delivered["commands"][0]["quick_session_id"] == session["id"]
    assert delivered["commands"][0]["position_magic"] == owner["magic_number"]


def test_quick_entry_is_delivered_on_live_only_after_explicit_arm(command_db, demo_account, monkeypatch):
    session, owner, bridge = _prepare_quick_entry(monkeypatch, live=True)
    with pytest.raises(ValueError, match="Real-account execution is disabled"):
        commands.queue_quick_session_entry("profile-a", session["id"], "signal-a")
    with pytest.raises(ValueError, match="Real-account execution is disabled"):
        commands.arm_live_quick_execution("profile-a", risk_percent=0.15)

def test_live_position_closure_remains_available_after_new_entry_disarm(command_db, monkeypatch):
    _configure_live_terminal(monkeypatch)
    with pytest.raises(ValueError, match="Real-account execution is disabled"):
        commands.queue_demo_position_management(
            "profile-a", action="CLOSE", position_ticket="99001",
            close_volume=0.10, owner_magic=987654321,
            owner_comment="KQABCDEF1234",
        )

def test_active_broker_quick_session_blocks_generic_untagged_signal_orders(command_db, demo_account):
    now = datetime.now(timezone.utc)
    with command_db() as db:
        db.execute("""
            CREATE TABLE quick_trading_sessions (
                id TEXT PRIMARY KEY, account_id TEXT, execution_mode TEXT, status TEXT
            )
        """)
        db.execute("""
            CREATE TABLE quick_session_execution_ownership (
                session_id TEXT PRIMARY KEY, profile_id TEXT
            )
        """)
        db.execute(
            "INSERT INTO quick_trading_sessions VALUES (?,?,?,?)",
            ("quick-session-1", "broker:profile-a:12345", "BROKER_MONITOR_ONLY", "RUNNING"),
        )
        db.execute(
            "INSERT INTO quick_session_execution_ownership VALUES (?,?)",
            ("quick-session-1", "profile-a"),
        )
    result = commands.poll_demo_execution_commands("profile-a", terminal_id="terminal-a")
    assert result["count"] == 0
    with command_db() as db:
        assert db.execute("SELECT COUNT(*) FROM mt5_execution_commands").fetchone()[0] == 0


def test_close_reconciliation_aggregates_partial_broker_deals_to_requested_volume(command_db, demo_account):
    close_id = "11223344556677889900aabbccddeeff"
    with command_db() as db:
        db.execute(
            "INSERT INTO mt5_execution_commands (command_id,profile_id,signal_id,broker,account_id,server_name,command_type,position_ticket,close_volume,position_magic,position_comment,symbol,direction,volume,entry_price,max_entry_deviation,stop_loss,take_profit,risk_percent,risk_cash,estimated_margin,state,expires_at,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (close_id,"profile-a","position:90002:"+close_id,"HEADWAY","12345","Headway-Demo","CLOSE","90002",0.10,123456,"KQABCDEF1234","EURUSD","BUY",0.10,1.1010,0,1.0990,1.1030,0,0,0,"UNKNOWN",(datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat(),datetime.now(timezone.utc).isoformat(),datetime.now(timezone.utc).isoformat()),
        )
    deals=[
        {"ticket":"deal-close-a","position_id":"90002","comment":"KQABCDEF1234:"+close_id[:12],"entry":"OUT","price":1.1010,"volume":0.05,"magic":123456},
        {"ticket":"deal-close-b","position_id":"90002","comment":"KQABCDEF1234:"+close_id[:12],"entry":"OUT","price":1.1012,"volume":0.05,"magic":123456},
    ]
    result=commands.reconcile_demo_execution_commands(
        "profile-a",broker="HEADWAY",account_id="12345",
        server_name="Headway-Demo",positions=[],deals=deals,
    )
    assert result=={"matched":1,"updated":1}
    with command_db() as db:
        row=db.execute("SELECT state,filled_volume,fill_price FROM mt5_execution_commands WHERE command_id=?",(close_id,)).fetchone()
    assert row["state"]=="EXECUTED"
    assert row["filled_volume"]==pytest.approx(0.10)
    assert row["fill_price"]==pytest.approx(1.1011)


def test_close_reconciliation_does_not_accept_insufficient_partial_fill(command_db, demo_account):
    close_id = "22334455667788990011aabbccddeeff"
    with command_db() as db:
        db.execute(
            "INSERT INTO mt5_execution_commands (command_id,profile_id,signal_id,broker,account_id,server_name,command_type,position_ticket,close_volume,position_magic,position_comment,symbol,direction,volume,entry_price,max_entry_deviation,stop_loss,take_profit,risk_percent,risk_cash,estimated_margin,state,expires_at,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (close_id,"profile-a","position:90003:"+close_id,"HEADWAY","12345","Headway-Demo","CLOSE","90003",0.10,123456,"KQABCDEF1234","EURUSD","BUY",0.10,1.1010,0,1.0990,1.1030,0,0,0,"UNKNOWN",(datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat(),datetime.now(timezone.utc).isoformat(),datetime.now(timezone.utc).isoformat()),
        )
    result=commands.reconcile_demo_execution_commands(
        "profile-a",broker="HEADWAY",account_id="12345",
        server_name="Headway-Demo",positions=[],deals=[{
            "ticket":"deal-close-partial","position_id":"90003","comment":"KQABCDEF1234:"+close_id[:12],
            "entry":"OUT","price":1.1010,"volume":0.05,"magic":123456,
        }],
    )
    assert result=={"matched":1,"updated":1}
    with command_db() as db:
        row=db.execute(
            "SELECT state,filled_volume,fill_price,result_json FROM mt5_execution_commands WHERE command_id=?",
            (close_id,),
        ).fetchone()
    assert row["state"]=="UNKNOWN"
    assert row["filled_volume"]==pytest.approx(0.05)
    assert row["fill_price"]==pytest.approx(1.1010)
    assert json.loads(row["result_json"]) == {
        "source":"BROKER_HEARTBEAT_RECONCILIATION",
        "status":"PARTIAL_FILL_RECONCILIATION",
        "requested_volume":0.10,
        "observed_volume":0.05,
        "remaining_volume":pytest.approx(0.05),
        "reconciliation_required":True,
    }


def test_live_quick_disarm_quarantines_delivered_entries_without_blocking_management(command_db, demo_account, monkeypatch):
    session, owner, bridge = _prepare_quick_entry(monkeypatch, live=True)
    with pytest.raises(ValueError, match="Real-account execution is disabled"):
        commands.arm_live_quick_execution("profile-a", risk_percent=0.15)
    with pytest.raises(ValueError, match="Real-account execution is disabled"):
        commands.queue_quick_session_entry("profile-a", session["id"], "signal-a")

def test_quick_open_reconciliation_aggregates_partial_broker_fills(command_db, demo_account):
    command_id = "3344556677889900aabbccddeeff0011"
    entry_comment = "KQABCDEF1234:" + command_id[:12]
    with command_db() as db:
        db.execute(
            "INSERT INTO mt5_execution_commands (command_id,profile_id,signal_id,broker,account_id,server_name,command_type,quick_session_id,position_magic,position_comment,symbol,direction,volume,entry_price,max_entry_deviation,stop_loss,take_profit,risk_percent,risk_cash,estimated_margin,state,expires_at,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (command_id,"profile-a","signal-quick-a","HEADWAY","12345","Headway-Demo","OPEN","quick-session-1",87654321,entry_comment,"EURUSD","BUY",0.10,1.1000,0.0010,1.0990,1.1020,0.25,2.5,10.0,"UNKNOWN",(datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat(),datetime.now(timezone.utc).isoformat(),datetime.now(timezone.utc).isoformat()),
        )
    deals=[
        {"ticket":"deal-open-a","comment":entry_comment,"entry":"IN","price":1.1001,"volume":0.04,"magic":87654321},
        {"ticket":"deal-open-b","comment":entry_comment,"entry":"IN","price":1.1003,"volume":0.06,"magic":87654321},
    ]
    result=commands.reconcile_demo_execution_commands(
        "profile-a",broker="HEADWAY",account_id="12345",
        server_name="Headway-Demo",positions=[],deals=deals,
    )
    assert result=={"matched":1,"updated":1}
    with command_db() as db:
        row=db.execute("SELECT state,filled_volume,fill_price,terminal_ticket FROM mt5_execution_commands WHERE command_id=?",(command_id,)).fetchone()
    assert row["state"]=="EXECUTED"
    assert row["filled_volume"]==pytest.approx(0.10)
    assert row["fill_price"]==pytest.approx(1.10022)
    assert "deal-open-a" in row["terminal_ticket"]
    assert "deal-open-b" in row["terminal_ticket"]


def test_broker_quick_start_blocks_unowned_pending_generic_entries(command_db, demo_account):
    commands.poll_demo_execution_commands("profile-a", terminal_id="terminal-a")
    with pytest.raises(ValueError, match="unowned MT5 entry commands"):
        commands.ensure_no_unowned_pending_open_commands("profile-a", "12345")
    with command_db() as db:
        db.execute(
            "UPDATE mt5_execution_commands SET state='REJECTED' WHERE profile_id=? AND quick_session_id IS NULL",
            ("profile-a",),
        )
    commands.ensure_no_unowned_pending_open_commands("profile-a", "12345")

def test_uncertain_long_close_reconciliation_rejects_other_strategy_comment(command_db, demo_account):
    close_id = "1234567890abcdef1234567890abcdef"
    with command_db() as db:
        db.execute(
            "INSERT INTO mt5_execution_commands (command_id,profile_id,signal_id,broker,account_id,server_name,command_type,position_ticket,close_volume,position_magic,position_comment,symbol,direction,volume,entry_price,max_entry_deviation,stop_loss,take_profit,risk_percent,risk_cash,estimated_margin,state,expires_at,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (close_id,"profile-a","position:90004:"+close_id,"HEADWAY","12345","Headway-Demo","CLOSE","90004",0.10,123456,"KLACCOUNT123456:abcdef012345","EURUSD","BUY",0.10,1.1010,0,1.0990,1.1030,0,0,0,"UNKNOWN",(datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat(),datetime.now(timezone.utc).isoformat(),datetime.now(timezone.utc).isoformat()),
        )
    result = commands.reconcile_demo_execution_commands(
        "profile-a", broker="HEADWAY", account_id="12345",
        server_name="Headway-Demo", positions=[],
        deals=[{
            "ticket": "deal-foreign-close",
            "comment": "KQOTHERACCOUNT:" + close_id[:12],
            "entry": "OUT", "price": 1.1012, "volume": 0.10, "magic": 123456,
        }],
    )
    assert result == {"matched": 0, "updated": 0}
    with command_db() as db:
        row = db.execute(
            "SELECT state FROM mt5_execution_commands WHERE command_id=?", (close_id,)
        ).fetchone()
    assert row["state"] == "UNKNOWN"


def test_repeated_position_close_request_is_atomic_and_returns_original_volume(command_db, demo_account, monkeypatch):
    original = commands.get_bridge_status
    position = {
        "ticket": "90011", "position_id": "90011", "symbol": "EURUSD", "direction": "BUY",
        "volume": 0.25, "price_open": 1.1000, "price_current": 1.1010,
        "stop_loss": 1.0990, "take_profit": 1.1030,
        "magic": 123456, "comment": "KITT:abcdef0123456789",
    }
    monkeypatch.setattr(commands, "get_bridge_status", lambda profile_id: {
        **original(profile_id), "positions": [position],
    })

    first = commands.queue_demo_position_management(
        "profile-a", action="CLOSE", position_ticket="90011", close_volume=0.10,
    )
    retry = commands.queue_demo_position_management(
        "profile-a", action="CLOSE", position_ticket="90011", close_volume=0.15,
    )

    assert retry["command_id"] == first["command_id"]
    assert retry["already_queued"] is True
    assert retry["requested_volume"] == pytest.approx(0.10)
    with command_db() as db:
        rows = db.execute(
            """SELECT COUNT(*) AS count, MAX(close_volume) AS close_volume
               FROM mt5_execution_commands
               WHERE profile_id=? AND position_ticket=? AND command_type='CLOSE'""",
            ("profile-a", "90011"),
        ).fetchone()
    assert rows["count"] == 1
    assert rows["close_volume"] == pytest.approx(0.10)





def test_expired_unknown_long_open_reserves_aggregate_margin(command_db, demo_account, monkeypatch):
    from app.services import long_trading_ownership as long_owner

    ownership = {
        "profile_id": "profile-a", "broker": "HEADWAY",
        "broker_account_id": "12345", "server_name": "Headway-Demo",
        "magic_number": 7654321, "comment_tag": "KL0123456789",
    }
    limits = {
        "risk_percent": 0.25, "max_positions": 3,
        "max_total_risk_percent": 1.0,
    }
    monkeypatch.setattr(long_owner, "get_long_trading_ownership", lambda profile_id: ownership)
    monkeypatch.setattr(long_owner, "read_long_trading_activation", lambda profile_id: {"enabled": True, "account_mode": "DEMO"})
    monkeypatch.setattr(long_owner, "read_long_trading_risk_limits", lambda profile_id: limits)
    monkeypatch.setattr(long_owner, "identify_long_positions", lambda profile_id, snapshot: {
        "ownership": ownership, "owned_positions": [], "owned_position_count": 0,
        "ownership_verified": True,
    })
    expired = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    now = datetime.now(timezone.utc).isoformat()
    with command_db() as db:
        db.execute("UPDATE live_bridge_signals SET owner_strategy='LONG' WHERE signal_id='signal-a'")
        db.execute(
            """INSERT INTO mt5_execution_commands
            (command_id,profile_id,signal_id,broker,account_id,server_name,command_type,
             owner_strategy,long_account_id,position_magic,position_comment,symbol,direction,
             volume,entry_price,max_entry_deviation,stop_loss,take_profit,risk_percent,
             risk_cash,estimated_margin,state,expires_at,created_at,updated_at)
            VALUES (?,?,?,?,?,?,'OPEN','LONG',?,?,?,?,?,?,?,?,?,?,?,?,?,'UNKNOWN',?,?,?)""",
            (
                "unknown-long-margin", "profile-a", "previous-long-margin-signal",
                "HEADWAY", "12345", "Headway-Demo", ownership["comment_tag"],
                ownership["magic_number"], ownership["comment_tag"] + ":abcdef012345",
                "XAUUSD", "BUY", 0.10, 2000.0, 1.0, 1990.0, 2020.0,
                0.25, 1.0, 2400.0, expired, now, now,
            ),
        )

    with pytest.raises(ValueError, match="aggregate pending margin limit"):
        commands.queue_long_trading_entry("profile-a", "signal-a")


def test_pending_long_commands_with_invalid_risk_reservation_block_new_entries(
    command_db, demo_account, monkeypatch,
):
    from app.services import long_trading_ownership as long_owner

    ownership = {
        "profile_id": "profile-a", "broker": "HEADWAY",
        "broker_account_id": "12345", "server_name": "Headway-Demo",
        "magic_number": 7654321, "comment_tag": "KL0123456789",
    }
    limits = {
        "risk_percent": 0.25, "max_positions": 3,
        "max_total_risk_percent": 1.0,
    }
    monkeypatch.setattr(long_owner, "get_long_trading_ownership", lambda profile_id: ownership)
    monkeypatch.setattr(long_owner, "read_long_trading_activation", lambda profile_id: {"enabled": True, "account_mode": "DEMO"})
    monkeypatch.setattr(long_owner, "read_long_trading_risk_limits", lambda profile_id: limits)
    monkeypatch.setattr(long_owner, "identify_long_positions", lambda profile_id, snapshot: {
        "ownership": ownership, "owned_positions": [], "owned_position_count": 0,
        "ownership_verified": True,
    })
    expired = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    now = datetime.now(timezone.utc).isoformat()
    with command_db() as db:
        db.execute("UPDATE live_bridge_signals SET owner_strategy='LONG' WHERE signal_id='signal-a'")
        db.execute(
            """INSERT INTO mt5_execution_commands
            (command_id,profile_id,signal_id,broker,account_id,server_name,command_type,
             owner_strategy,long_account_id,position_magic,position_comment,symbol,direction,
             volume,entry_price,max_entry_deviation,stop_loss,take_profit,risk_percent,
             risk_cash,estimated_margin,state,expires_at,created_at,updated_at)
            VALUES (?,?,?,?,?,?,'OPEN','LONG',?,?,?,?,?,?,?,?,?,?,?,?,?,'UNKNOWN',?,?,?)""",
            (
                "unknown-long-invalid-risk", "profile-a", "previous-long-invalid-risk",
                "HEADWAY", "12345", "Headway-Demo", ownership["comment_tag"],
                ownership["magic_number"], ownership["comment_tag"] + ":abcdef012345",
                "XAUUSD", "BUY", 0.10, 2000.0, 1.0, 1990.0, 2020.0,
                0.25, -1.0, 100.0, expired, now, now,
            ),
        )

    with pytest.raises(ValueError, match="incomplete or invalid risk and margin reservations"):
        commands.queue_long_trading_entry("profile-a", "signal-a")


def test_long_entry_rejects_truncated_broker_position_snapshot(command_db, demo_account, monkeypatch):
    from app.services import long_trading_ownership as long_owner

    ownership = {
        "profile_id": "profile-a", "broker": "HEADWAY",
        "broker_account_id": "12345", "server_name": "Headway-Demo",
        "magic_number": 7654321, "comment_tag": "KL0123456789",
    }
    monkeypatch.setattr(long_owner, "get_long_trading_ownership", lambda profile_id: ownership)
    monkeypatch.setattr(long_owner, "read_long_trading_activation", lambda profile_id: {"enabled": True, "account_mode": "DEMO"})
    original_bridge = commands.get_bridge_status("profile-a")
    monkeypatch.setattr(commands, "get_bridge_status", lambda profile_id: {
        **original_bridge, "positions_truncated": True,
    })
    monkeypatch.setattr(long_owner, "identify_long_positions", lambda profile_id, snapshot: {
        "ownership": ownership, "owned_positions": [], "owned_position_count": 0,
        "ownership_verified": True,
    })
    with command_db() as db:
        db.execute("UPDATE live_bridge_signals SET owner_strategy='LONG' WHERE signal_id='signal-a'")

    with pytest.raises(ValueError, match="complete, non-truncated broker position snapshot"):
        commands.queue_long_trading_entry("profile-a", "signal-a")


def test_expired_unknown_long_open_still_consumes_aggregate_risk(command_db, demo_account, monkeypatch):
    from app.services import long_trading_ownership as long_owner

    ownership = {
        "profile_id": "profile-a", "broker": "HEADWAY",
        "broker_account_id": "12345", "server_name": "Headway-Demo",
        "magic_number": 7654321, "comment_tag": "KL0123456789",
    }
    limits = {
        "risk_percent": 0.25, "max_positions": 3,
        "max_total_risk_percent": 1.0,
    }
    monkeypatch.setattr(long_owner, "get_long_trading_ownership", lambda profile_id: ownership)
    monkeypatch.setattr(long_owner, "read_long_trading_activation", lambda profile_id: {"enabled": True, "account_mode": "DEMO"})
    monkeypatch.setattr(long_owner, "read_long_trading_risk_limits", lambda profile_id: limits)
    monkeypatch.setattr(long_owner, "identify_long_positions", lambda profile_id, snapshot: {
        "ownership": ownership, "owned_positions": [], "owned_position_count": 0,
        "ownership_verified": True,
    })
    expired = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    now = datetime.now(timezone.utc).isoformat()
    with command_db() as db:
        db.execute("UPDATE live_bridge_signals SET owner_strategy='LONG' WHERE signal_id='signal-a'")
        db.execute(
            """INSERT INTO mt5_execution_commands
            (command_id,profile_id,signal_id,broker,account_id,server_name,command_type,
             owner_strategy,long_account_id,position_magic,position_comment,symbol,direction,
             volume,entry_price,max_entry_deviation,stop_loss,take_profit,risk_percent,
             risk_cash,estimated_margin,state,expires_at,created_at,updated_at)
            VALUES (?,?,?,?,?,?,'OPEN','LONG',?,?,?,?,?,?,?,?,?,?,?,?,?,'UNKNOWN',?,?,?)""",
            (
                "unknown-long-open", "profile-a", "previous-long-signal",
                "HEADWAY", "12345", "Headway-Demo", ownership["comment_tag"],
                ownership["magic_number"], ownership["comment_tag"] + ":abcdef012345",
                "XAUUSD", "BUY", 0.10, 2000.0, 1.0, 1990.0, 2020.0,
                0.25, 90.0, 100.0, expired, now, now,
            ),
        )

    with pytest.raises(ValueError, match="aggregate risk limit"):
        commands.queue_long_trading_entry("profile-a", "signal-a")


def test_long_queue_rejects_non_finite_approved_atr(command_db, demo_account, monkeypatch):
    from app.services import long_trading_ownership as long_owner

    ownership = {
        "profile_id": "profile-a", "broker": "HEADWAY",
        "broker_account_id": "12345", "server_name": "Headway-Demo",
        "magic_number": 7654321, "comment_tag": "KL0123456789",
    }
    limits = {
        "risk_percent": 0.25, "max_positions": 3,
        "max_total_risk_percent": 1.0,
    }
    monkeypatch.setattr(long_owner, "get_long_trading_ownership", lambda profile_id: ownership)
    monkeypatch.setattr(long_owner, "read_long_trading_activation", lambda profile_id: {"enabled": True, "account_mode": "DEMO"})
    monkeypatch.setattr(long_owner, "read_long_trading_risk_limits", lambda profile_id: limits)
    monkeypatch.setattr(long_owner, "identify_long_positions", lambda profile_id, snapshot: {
        "ownership": ownership, "owned_positions": [], "owned_position_count": 0,
        "ownership_verified": True,
    })
    with command_db() as db:
        db.execute(
            "UPDATE live_bridge_signals SET owner_strategy='LONG', risk_assessment_json=? WHERE signal_id='signal-a'",
            ('{"atr":NaN}',),
        )

    with pytest.raises(ValueError, match="finite positive approved ATR"):
        commands.queue_long_trading_entry("profile-a", "signal-a")

def test_delivered_long_open_can_be_acknowledged_after_runtime_is_disabled(command_db, demo_account, monkeypatch):
    from app.services import long_trading_ownership as long_owner

    command = commands.poll_demo_execution_commands(
        "profile-a", terminal_id="terminal-long"
    )["commands"][0]
    with command_db() as db:
        db.execute(
            """UPDATE mt5_execution_commands
               SET owner_strategy='LONG', long_account_id=?, state='UNKNOWN',
                   result_json='{"reason":"Long runtime disabled after broker delivery","reconciliation_required":true}'
               WHERE command_id=?""",
            ("KL0123456789", command["command_id"]),
        )
    monkeypatch.setattr(
        long_owner, "read_long_trading_activation",
        lambda profile_id: {"enabled": False},
    )

    result = commands.acknowledge_demo_execution_command(
        "profile-a", command["command_id"], terminal_id="terminal-long",
        outcome="EXECUTED", terminal_ticket="90099",
        fill_price=1.1002, filled_volume=0.25,
    )

    assert result["state"] == "EXECUTED"
    with command_db() as db:
        row = db.execute(
            "SELECT state,terminal_ticket,filled_volume FROM mt5_execution_commands WHERE command_id=?",
            (command["command_id"],),
        ).fetchone()
    assert row["state"] == "EXECUTED"
    assert row["terminal_ticket"] == "90099"
    assert row["filled_volume"] == pytest.approx(0.25)

def test_delivered_command_timeout_becomes_unknown_and_accepts_late_terminal_result(command_db, demo_account):
    command = commands.poll_demo_execution_commands(
        "profile-a", terminal_id="terminal-timeout"
    )["commands"][0]
    with command_db() as db:
        db.execute(
            "UPDATE mt5_execution_commands SET expires_at=? WHERE command_id=?",
            ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(), command["command_id"]),
        )

    commands.poll_demo_execution_commands("profile-a", terminal_id="terminal-timeout")
    with command_db() as db:
        row = db.execute(
            "SELECT state FROM mt5_execution_commands WHERE command_id=?",
            (command["command_id"],),
        ).fetchone()
    assert row["state"] == "UNKNOWN"

    result = commands.acknowledge_demo_execution_command(
        "profile-a", command["command_id"], terminal_id="terminal-timeout",
        outcome="EXECUTED", terminal_ticket="90100",
        fill_price=1.1003, filled_volume=0.25,
    )
    assert result["state"] == "EXECUTED"


def test_command_reconciliation_requires_exact_mt5_server_binding(command_db, demo_account):
    command = commands.poll_demo_execution_commands(
        "profile-a", terminal_id="terminal-server"
    )["commands"][0]
    commands.acknowledge_demo_execution_command(
        "profile-a", command["command_id"], terminal_id="terminal-server",
        outcome="UNKNOWN", reason="response interrupted",
    )
    with command_db() as db:
        db.execute(
            "UPDATE mt5_execution_commands SET server_name='Headway-OtherServer' WHERE command_id=?",
            (command["command_id"],),
        )

    result = commands.reconcile_demo_execution_commands(
        "profile-a", broker="HEADWAY", account_id="12345",
        server_name="Headway-Demo", positions=[],
        deals=[{
            "ticket": "deal-wrong-server",
            "comment": "KITT:" + command["command_id"][:16],
            "entry": "IN", "price": 1.1002, "volume": 0.25,
        }],
    )

    assert result == {"matched": 0, "updated": 0}
    with command_db() as db:
        row = db.execute(
            "SELECT state FROM mt5_execution_commands WHERE command_id=?",
            (command["command_id"],),
        ).fetchone()
    assert row["state"] == "UNKNOWN"


def test_execution_acknowledgement_requires_exact_broker_server(command_db, demo_account):
    command = commands.poll_demo_execution_commands(
        "profile-a", terminal_id="terminal-server-ack"
    )["commands"][0]
    with command_db() as db:
        db.execute(
            "UPDATE mt5_execution_commands SET server_name='Headway-OtherServer' WHERE command_id=?",
            (command["command_id"],),
        )

    with pytest.raises(ValueError, match="different broker server"):
        commands.acknowledge_demo_execution_command(
            "profile-a", command["command_id"], terminal_id="terminal-server-ack",
            outcome="REJECTED", reason="test",
        )

    with command_db() as db:
        row = db.execute(
            "SELECT state FROM mt5_execution_commands WHERE command_id=?",
            (command["command_id"],),
        ).fetchone()
    assert row["state"] == "DELIVERED"


def test_pending_command_from_previous_account_is_not_delivered_after_profile_switch(
    command_db, demo_account, monkeypatch,
):
    original_bridge = commands.get_bridge_status
    command = commands.poll_demo_execution_commands(
        "profile-a", terminal_id="stable-terminal",
    )["commands"][0]
    with command_db() as db:
        db.execute(
            "UPDATE mt5_execution_commands SET state='QUEUED',terminal_id=NULL WHERE command_id=?",
            (command["command_id"],),
        )

    monkeypatch.setattr(
        commands, "get_profile_broker",
        lambda profile_id: {
            "broker": "HEADWAY", "account_id": "other-999",
            "server_name": "Headway-Demo",
        },
    )
    monkeypatch.setattr(
        commands, "get_bridge_status",
        lambda profile_id: {
            **original_bridge(profile_id),
            "account_id": "other-999",
        },
    )
    result = commands.poll_demo_execution_commands(
        "profile-a", terminal_id="stable-terminal",
    )
    assert result["count"] == 0
    with command_db() as db:
        row = db.execute(
            "SELECT state,account_id FROM mt5_execution_commands WHERE command_id=?",
            (command["command_id"],),
        ).fetchone()
    assert row["state"] == "QUEUED"
    assert row["account_id"] == "12345"


def test_delivered_command_timeout_is_quarantined_until_broker_reconciliation(
    command_db, demo_account, monkeypatch,
):
    command = commands.poll_demo_execution_commands(
        "profile-a", terminal_id="terminal-a",
    )["commands"][0]
    future = datetime.now(timezone.utc) + timedelta(minutes=15)
    monkeypatch.setattr(commands, "_now", lambda: future)

    retry = commands.poll_demo_execution_commands(
        "profile-a", terminal_id="terminal-a",
    )
    assert retry["count"] == 0
    with command_db() as db:
        row = db.execute(
            "SELECT state,result_json,terminal_id FROM mt5_execution_commands WHERE command_id=?",
            (command["command_id"],),
        ).fetchone()
    assert row["state"] == "UNKNOWN"
    assert row["terminal_id"] == "terminal-a"
    assert json.loads(row["result_json"])["reconciliation_required"] is True

    # UNKNOWN is never reissued as a fresh order after a restart or timeout.
    retry_again = commands.poll_demo_execution_commands(
        "profile-a", terminal_id="terminal-a",
    )
    assert retry_again["count"] == 0


def test_broker_replacement_quarantines_old_commands_even_if_profile_switches_back(
    command_db, demo_account, monkeypatch,
):
    from app.live import accounts

    monkeypatch.setattr(accounts, "get_connection", command_db)

    with command_db() as db:
        db.execute("""
            CREATE TABLE live_quick_execution_permissions (
                profile_id TEXT PRIMARY KEY, armed INTEGER NOT NULL, updated_at TEXT NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE live_long_execution_permissions (
                profile_id TEXT PRIMARY KEY, armed INTEGER NOT NULL, updated_at TEXT NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE long_trading_runtime_state (
                profile_id TEXT PRIMARY KEY, enabled INTEGER NOT NULL, updated_at TEXT NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE quick_trading_sessions (
                id TEXT PRIMARY KEY, account_id TEXT NOT NULL, execution_mode TEXT NOT NULL,
                status TEXT NOT NULL, close_reason TEXT, close_requested_at TEXT, updated_at TEXT NOT NULL
            )
        """)
        db.execute("INSERT INTO live_quick_execution_permissions VALUES ('profile-a',1,'old')")
        db.execute("INSERT INTO live_long_execution_permissions VALUES ('profile-a',1,'old')")
        db.execute("INSERT INTO long_trading_runtime_state VALUES ('profile-a',1,'old')")
    accounts.bind_profile_broker(
        "profile-a", "HEADWAY", "12345", server_name="Headway-Demo",
    )
    with command_db() as db:
        db.execute("""
            INSERT INTO live_bridge_signals
            SELECT 'signal-b',profile_id,owner_strategy,broker,account_id,setup_id,
                   risk_assessment_json,symbol,direction,entry_price,stop_loss,target_1,
                   state,expires_at,created_at
            FROM live_bridge_signals WHERE signal_id='signal-a'
        """)

    delivered = commands.poll_demo_execution_commands(
        "profile-a", terminal_id="terminal-a", limit=2,
    )
    assert delivered["count"] == 2
    queued_id, delivered_id = [item["command_id"] for item in delivered["commands"]]
    with command_db() as db:
        db.execute(
            "INSERT INTO quick_trading_sessions VALUES (?,?,?,?,?,?,?)",
            ("quick-a","broker:profile-a:12345","BROKER_MONITOR_ONLY","RUNNING",None,None,"old"),
        )
    with command_db() as db:
        db.execute(
            "UPDATE mt5_execution_commands SET state='QUEUED',terminal_id=NULL WHERE command_id=?",
            (queued_id,),
        )

    accounts.bind_profile_broker(
        "profile-a", "EXNESS", "other-999",
        replace_existing=True, server_name="Exness-Demo",
    )
    with command_db() as db:
        states = {
            row["command_id"]: (row["state"], row["result_json"], row["terminal_id"])
            for row in db.execute(
                "SELECT command_id,state,result_json,terminal_id FROM mt5_execution_commands"
            ).fetchall()
        }
    assert states[queued_id][0] == "EXPIRED"
    assert states[delivered_id][0] == "UNKNOWN"
    assert states[delivered_id][2] == "terminal-a"
    assert json.loads(states[delivered_id][1])["reconciliation_required"] is True
    with command_db() as db:
        assert db.execute(
            "SELECT armed FROM live_quick_execution_permissions WHERE profile_id='profile-a'"
        ).fetchone()["armed"] == 0
        assert db.execute(
            "SELECT armed FROM live_long_execution_permissions WHERE profile_id='profile-a'"
        ).fetchone()["armed"] == 0
        assert db.execute(
            "SELECT enabled FROM long_trading_runtime_state WHERE profile_id='profile-a'"
        ).fetchone()["enabled"] == 0
        quick = db.execute(
            "SELECT status,close_reason FROM quick_trading_sessions WHERE id='quick-a'"
        ).fetchone()
        assert quick["status"] == "CLOSING"
        assert quick["close_reason"] == "BROKER_ACCOUNT_CHANGED"

    # Switching back must not resurrect either command or any prior arming.
    accounts.bind_profile_broker(
        "profile-a", "HEADWAY", "12345",
        replace_existing=True, server_name="Headway-Demo",
    )
    assert commands.poll_demo_execution_commands(
        "profile-a", terminal_id="terminal-a", limit=5,
    )["count"] == 0


def test_terminal_reconnect_and_restart_reuses_original_lease_without_duplicate_order(
    command_db, demo_account, monkeypatch,
):
    # The EA derives this stable ID from its terminal data directory, so a
    # restart of the same MT5 installation presents the same identity.
    terminal_id = "stable-terminal-data-path-fingerprint"
    first = commands.poll_demo_execution_commands(
        "profile-a", terminal_id=terminal_id,
    )
    assert first["count"] == 1
    command_id = first["commands"][0]["command_id"]

    original_gate = commands._position_management_terminal
    monkeypatch.setattr(commands, "_position_management_terminal", lambda *args: False)
    with pytest.raises(ValueError, match="matching authenticated Demo MT5 terminal"):
        commands.poll_demo_execution_commands(
            "profile-a", terminal_id=terminal_id,
        )

    with command_db() as db:
        row = db.execute(
            "SELECT state,terminal_id,delivery_count FROM mt5_execution_commands WHERE command_id=?",
            (command_id,),
        ).fetchone()
    assert row["state"] == "DELIVERED"
    assert row["terminal_id"] == terminal_id
    assert row["delivery_count"] == 1

    # Reconnection/restart of the same terminal resumes the same lease.
    monkeypatch.setattr(commands, "_position_management_terminal", original_gate)
    resumed = commands.poll_demo_execution_commands(
        "profile-a", terminal_id=terminal_id,
    )
    assert resumed["count"] == 1
    assert resumed["commands"][0]["command_id"] == command_id

    # A different terminal cannot take over a command with uncertain outcome.
    replacement = commands.poll_demo_execution_commands(
        "profile-a", terminal_id="different-terminal-installation",
    )
    assert replacement["count"] == 0
    with command_db() as db:
        row = db.execute(
            "SELECT state,terminal_id,delivery_count FROM mt5_execution_commands WHERE command_id=?",
            (command_id,),
        ).fetchone()
    assert row["state"] == "DELIVERED"
    assert row["terminal_id"] == terminal_id
    assert row["delivery_count"] == 2


def test_long_close_management_remains_deliverable_after_runtime_is_disabled(
    command_db, demo_account, monkeypatch,
):
    from app.services import long_trading_ownership as long_owner

    monkeypatch.setattr(
        long_owner, "read_long_trading_activation",
        lambda profile_id: {"enabled": False, "configured_enabled": False},
    )
    monkeypatch.setattr(
        "app.live.protective_stops.audit_protective_stops",
        lambda *args, **kwargs: {"status": "clear", "complete": True, "blockers": []},
    )
    monkeypatch.setattr(
        commands, "evaluate_account_wide_risk",
        lambda *args, **kwargs: {"status": "clear", "new_positions_allowed": True, "blockers": []},
    )
    command_id = "c0ffee00112233445566778899aabbcc"
    with command_db() as db:
        db.execute(
            """INSERT INTO mt5_execution_commands
            (command_id,profile_id,signal_id,broker,account_id,server_name,
             command_type,position_ticket,position_identifier,close_volume,
             position_magic,position_comment,owner_strategy,long_account_id,
             symbol,direction,volume,entry_price,max_entry_deviation,stop_loss,
             take_profit,risk_percent,risk_cash,estimated_margin,state,
             expires_at,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                command_id,"profile-a","position:99031:"+command_id,
                "HEADWAY","12345","Headway-Demo","CLOSE","99031","99031",0.05,
                7654321,"KL0123456789:abcdef123456","LONG","KL0123456789",
                "EURUSD","BUY",0.10,1.1010,0.0,1.0990,1.1030,0.0,0.0,0.0,
                "QUEUED",(datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat(),
                datetime.now(timezone.utc).isoformat(),datetime.now(timezone.utc).isoformat(),
            ),
        )

    result = commands.poll_demo_execution_commands("profile-a", terminal_id="terminal-long")
    assert result["count"] == 1
    assert result["commands"][0]["command_id"] == command_id
    assert result["commands"][0]["command_type"] == "CLOSE"
    assert result["commands"][0]["owner_strategy"] == "LONG"
    assert result["commands"][0]["close_volume"] == pytest.approx(0.05)


def test_live_modify_remains_deliverable_after_all_entry_permissions_are_off(command_db, monkeypatch):
    _configure_live_terminal(monkeypatch)
    with pytest.raises(ValueError, match="Real-account execution is disabled"):
        commands.queue_demo_position_management(
            "profile-a", action="MODIFY", position_ticket="99002",
            stop_loss=1.1005, take_profit=1.1030,
            owner_magic=987654321, owner_comment="KQABCDEF1234",
        )

@pytest.mark.parametrize("ownership_override", [
    {"magic": 123457, "comment": "KQABCDEF1234"},
    {"magic": 123456, "comment": "KQFOREIGN9999"},
])
def test_modify_reconciliation_requires_exact_position_ownership(
    command_db, demo_account, monkeypatch, ownership_override,
):
    command_id = "aabbccddeeff00112233445566778899"
    position = {
        "ticket": "99021", "position_id": "99021", "symbol": "EURUSD", "direction": "BUY",
        "volume": 0.10, "price_open": 1.1000, "price_current": 1.1010,
        "stop_loss": 1.1005, "take_profit": 1.1030,
        "magic": ownership_override["magic"],
        "comment": ownership_override["comment"],
    }
    original = commands.get_bridge_status
    monkeypatch.setattr(commands, "get_bridge_status", lambda profile_id: {
        **original(profile_id), "positions": [position],
    })
    with command_db() as db:
        db.execute(
            """INSERT INTO mt5_execution_commands
            (command_id,profile_id,signal_id,broker,account_id,server_name,
             command_type,position_ticket,position_magic,position_comment,
             symbol,direction,volume,entry_price,max_entry_deviation,stop_loss,
             take_profit,risk_percent,risk_cash,estimated_margin,state,
             expires_at,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                command_id, "profile-a", "modify:" + command_id, "HEADWAY",
                "12345", "Headway-Demo", "MODIFY", "99021", 123456,
                "KQABCDEF1234", "EURUSD", "BUY", 0.10, 1.1010, 0.0,
                1.1005, 1.1030, 0.0, 0.0, 0.0, "UNKNOWN",
                (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat(),
                datetime.now(timezone.utc).isoformat(),
                datetime.now(timezone.utc).isoformat(),
            ),
        )
    result = commands.reconcile_demo_execution_commands(
        "profile-a", broker="HEADWAY", account_id="12345",
        server_name="Headway-Demo", positions=[position], deals=[],
    )
    assert result == {"matched": 0, "updated": 0}
    with command_db() as db:
        row = db.execute(
            "SELECT state FROM mt5_execution_commands WHERE command_id=?",
            (command_id,),
        ).fetchone()
    assert row["state"] == "UNKNOWN"


def test_modify_reconciliation_resolves_only_exactly_owned_position(
    command_db, demo_account, monkeypatch,
):
    command_id = "bbccddeeff00112233445566778899aa"
    position = {
        "ticket": "99022", "position_id": "99022", "symbol": "EURUSD", "direction": "BUY",
        "volume": 0.10, "price_open": 1.1000, "price_current": 1.1010,
        "stop_loss": 1.1005, "take_profit": 1.1030,
        "magic": 123456, "comment": "KQABCDEF1234",
    }
    original = commands.get_bridge_status
    monkeypatch.setattr(commands, "get_bridge_status", lambda profile_id: {
        **original(profile_id), "positions": [position],
    })
    with command_db() as db:
        db.execute(
            """INSERT INTO mt5_execution_commands
            (command_id,profile_id,signal_id,broker,account_id,server_name,
             command_type,position_ticket,position_magic,position_comment,
             symbol,direction,volume,entry_price,max_entry_deviation,stop_loss,
             take_profit,risk_percent,risk_cash,estimated_margin,state,
             expires_at,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                command_id, "profile-a", "modify:" + command_id, "HEADWAY",
                "12345", "Headway-Demo", "MODIFY", "99022", 123456,
                "KQABCDEF1234", "EURUSD", "BUY", 0.10, 1.1010, 0.0,
                1.1005, 1.1030, 0.0, 0.0, 0.0, "UNKNOWN",
                (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat(),
                datetime.now(timezone.utc).isoformat(),
                datetime.now(timezone.utc).isoformat(),
            ),
        )
    result = commands.reconcile_demo_execution_commands(
        "profile-a", broker="HEADWAY", account_id="12345",
        server_name="Headway-Demo", positions=[position], deals=[],
    )
    assert result == {"matched": 1, "updated": 1}
    with command_db() as db:
        row = db.execute(
            "SELECT state,terminal_ticket FROM mt5_execution_commands WHERE command_id=?",
            (command_id,),
        ).fetchone()
    assert row["state"] == "EXECUTED"
    assert row["terminal_ticket"] == "99022"


@pytest.mark.parametrize("action", ["CLOSE", "MODIFY"])
def test_expired_unknown_management_command_blocks_duplicate_retry(
    command_db, demo_account, monkeypatch, action,
):
    command_id = "ccddeeff00112233445566778899aabb"
    position = {
        "ticket": "99031", "position_id": "99031", "symbol": "EURUSD", "direction": "BUY",
        "volume": 0.10, "price_open": 1.1000, "price_current": 1.1010,
        "stop_loss": 1.0990, "take_profit": 1.1030,
        "magic": 123456, "comment": "KQABCDEF1234",
    }
    original = commands.get_bridge_status
    monkeypatch.setattr(commands, "get_bridge_status", lambda profile_id: {
        **original(profile_id), "positions": [position],
    })
    past = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    now = datetime.now(timezone.utc).isoformat()
    with command_db() as db:
        db.execute(
            """INSERT INTO mt5_execution_commands
            (command_id,profile_id,signal_id,broker,account_id,server_name,
             command_type,owner_strategy,position_ticket,close_volume,
             position_magic,position_comment,symbol,direction,volume,entry_price,
             max_entry_deviation,stop_loss,take_profit,risk_percent,risk_cash,
             estimated_margin,state,expires_at,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                command_id, "profile-a", "position:99031:" + command_id,
                "HEADWAY", "12345", "Headway-Demo", action, "QUICK", "99031",
                0.10 if action == "CLOSE" else None, 123456, "KQABCDEF1234",
                "EURUSD", "BUY", 0.10, 1.1010, 0.0, 1.0990, 1.1030,
                0.0, 0.0, 0.0, "UNKNOWN", past, now, now,
            ),
        )
    if action == "CLOSE":
        retry = commands.queue_demo_position_management(
            "profile-a", action="CLOSE", position_ticket="99031",
            close_volume=0.10, owner_magic=123456,
            owner_comment="KQABCDEF1234",
        )
    else:
        retry = commands.queue_demo_position_management(
            "profile-a", action="MODIFY", position_ticket="99031",
            stop_loss=1.1005, take_profit=1.1030,
            owner_magic=123456, owner_comment="KQABCDEF1234",
        )
    assert retry["command_id"] == command_id
    assert retry["state"] == "UNKNOWN"
    assert retry["already_queued"] is True
    with command_db() as db:
        rows = db.execute(
            """SELECT COUNT(*) AS count FROM mt5_execution_commands
            WHERE profile_id='profile-a' AND position_ticket='99031'
              AND command_type=?""",
            (action,),
        ).fetchone()
    assert rows["count"] == 1


def test_close_reconciliation_rejects_matching_command_tag_on_different_position(command_db, demo_account):
    close_id = "33445566778899001122aabbccddeeff"
    with command_db() as db:
        db.execute(
            "INSERT INTO mt5_execution_commands (command_id,profile_id,signal_id,broker,account_id,server_name,command_type,position_ticket,close_volume,position_magic,position_comment,symbol,direction,volume,entry_price,max_entry_deviation,stop_loss,take_profit,risk_percent,risk_cash,estimated_margin,state,expires_at,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (close_id,"profile-a","position:90004:"+close_id,"HEADWAY","12345","Headway-Demo","CLOSE","90004",0.10,123456,"KQABCDEF1234","EURUSD","BUY",0.10,1.1010,0,1.0990,1.1030,0,0,0,"UNKNOWN",(datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat(),datetime.now(timezone.utc).isoformat(),datetime.now(timezone.utc).isoformat()),
        )
    result=commands.reconcile_demo_execution_commands(
        "profile-a",broker="HEADWAY",account_id="12345",
        server_name="Headway-Demo",positions=[],deals=[{
            "ticket":"deal-close-wrong-position","position_id":"90005",
            "comment":"KQABCDEF1234:"+close_id[:12],
            "entry":"OUT","price":1.1010,"volume":0.10,"magic":123456,
        }],
    )
    assert result == {"matched":0,"updated":0}
    with command_db() as db:
        row=db.execute("SELECT state FROM mt5_execution_commands WHERE command_id=?",(close_id,)).fetchone()
    assert row["state"] == "UNKNOWN"


def test_close_reconciliation_rejects_mixed_position_ids_for_same_command_suffix(command_db, demo_account):
    close_id = "44556677889900112233aabbccddeeff"
    with command_db() as db:
        db.execute(
            "INSERT INTO mt5_execution_commands (command_id,profile_id,signal_id,broker,account_id,server_name,command_type,position_ticket,close_volume,position_magic,position_comment,symbol,direction,volume,entry_price,max_entry_deviation,stop_loss,take_profit,risk_percent,risk_cash,estimated_margin,state,expires_at,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (close_id,"profile-a","position:90006:"+close_id,"HEADWAY","12345","Headway-Demo","CLOSE","90006",0.10,123456,"KQABCDEF1234","EURUSD","BUY",0.10,1.1010,0,1.0990,1.1030,0,0,0,"UNKNOWN",(datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat(),datetime.now(timezone.utc).isoformat(),datetime.now(timezone.utc).isoformat()),
        )
    deals = [
        {"ticket":"deal-close-right","position_id":"90006","comment":"KQABCDEF1234:"+close_id[:12],"entry":"OUT","price":1.1010,"volume":0.05,"magic":123456},
        {"ticket":"deal-close-wrong","position_id":"90007","comment":"KQABCDEF1234:"+close_id[:12],"entry":"OUT","price":1.1012,"volume":0.05,"magic":123456},
    ]
    result=commands.reconcile_demo_execution_commands(
        "profile-a",broker="HEADWAY",account_id="12345",
        server_name="Headway-Demo",positions=[],deals=deals,
    )
    assert result == {"matched":0,"updated":0}
    with command_db() as db:
        row=db.execute("SELECT state FROM mt5_execution_commands WHERE command_id=?",(close_id,)).fetchone()
    assert row["state"] == "UNKNOWN"


def test_late_ack_from_old_account_is_rejected_after_profile_rebind(command_db, demo_account, monkeypatch):
    original_bridge = commands.get_bridge_status
    command = commands.poll_demo_execution_commands(
        "profile-a", terminal_id="terminal-original-account",
    )["commands"][0]
    commands.acknowledge_demo_execution_command(
        "profile-a", command["command_id"],
        terminal_id="terminal-original-account",
        outcome="UNKNOWN", reason="terminal response was interrupted",
    )

    monkeypatch.setattr(
        commands, "get_profile_broker",
        lambda profile_id: {
            "broker": "HEADWAY", "account_id": "account-new",
            "server_name": "Headway-Demo",
        },
    )
    monkeypatch.setattr(
        commands, "get_bridge_status",
        lambda profile_id: {
            **original_bridge(profile_id),
            "account_id": "account-new",
            "server": "Headway-Demo",
            "authenticated": True,
            "connected": True,
            "trading_allowed": True,
            "account_snapshot_usable": True,
        },
    )

    with pytest.raises(ValueError, match="different account"):
        commands.acknowledge_demo_execution_command(
            "profile-a", command["command_id"],
            terminal_id="terminal-original-account",
            outcome="EXECUTED", terminal_ticket="99100",
            fill_price=1.1004, filled_volume=0.25,
        )

    with command_db() as db:
        row = db.execute(
            "SELECT state,account_id,terminal_id FROM mt5_execution_commands WHERE command_id=?",
            (command["command_id"],),
        ).fetchone()
    assert row["state"] == "UNKNOWN"
    assert row["account_id"] == "12345"
    assert row["terminal_id"] == "terminal-original-account"


def test_position_management_persists_stable_identifier_and_survives_ticket_migration(
    command_db, demo_account, monkeypatch,
):
    original = commands.get_bridge_status
    position = {
        "ticket": "90021", "position_id": "70021", "symbol": "EURUSD",
        "direction": "BUY", "volume": 0.10, "price_open": 1.1000,
        "price_current": 1.1010, "stop_loss": 1.0990, "take_profit": 1.1030,
        "magic": 123456, "comment": "KLACCOUNT123456:entrytag",
    }
    monkeypatch.setattr(commands, "get_bridge_status", lambda profile_id: {
        **original(profile_id), "positions": [position],
    })
    queued = commands.queue_demo_position_management(
        "profile-a", action="CLOSE", position_ticket="90021",
        close_volume=0.10, owner_magic=123456,
        owner_comment="KLACCOUNT123456:entrytag",
        owner_strategy="LONG", long_account_id="KLACCOUNT123456",
    )
    assert queued["position_identifier"] == "70021"
    delivered = commands.poll_demo_execution_commands(
        "profile-a", terminal_id="terminal-stable-id",
    )
    assert delivered["count"] == 1
    assert delivered["commands"][0]["position_identifier"] == "70021"
    with command_db() as db:
        row = db.execute(
            "SELECT position_ticket,position_identifier FROM mt5_execution_commands WHERE command_id=?",
            (queued["command_id"],),
        ).fetchone()
    assert row["position_ticket"] == "90021"
    assert row["position_identifier"] == "70021"


def test_close_reconciliation_matches_stable_identifier_after_ticket_migration(
    command_db, demo_account,
):
    command_id = "556677889900aabbccddeeff00112233"
    with command_db() as db:
        db.execute(
            """INSERT INTO mt5_execution_commands
            (command_id,profile_id,signal_id,broker,account_id,server_name,
             command_type,position_ticket,position_identifier,close_volume,
             position_magic,position_comment,symbol,direction,volume,entry_price,
             max_entry_deviation,stop_loss,take_profit,risk_percent,risk_cash,
             estimated_margin,state,expires_at,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                command_id, "profile-a", "position:90022:"+command_id,
                "HEADWAY", "12345", "Headway-Demo", "CLOSE", "90022", "70022",
                0.10, 123456, "KLACCOUNT123456:entrytag", "EURUSD", "BUY",
                0.10, 1.1010, 0.0, 1.0990, 1.1030, 0.0, 0.0, 0.0,
                "UNKNOWN", (datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat(),
                datetime.now(timezone.utc).isoformat(), datetime.now(timezone.utc).isoformat(),
            ),
        )
    result = commands.reconcile_demo_execution_commands(
        "profile-a", broker="HEADWAY", account_id="12345",
        server_name="Headway-Demo", positions=[], deals=[{
            "ticket": "close-deal-70022", "position_id": "70022",
            "comment": "KLACCOUNT123456:" + command_id[:12],
            "entry": "OUT", "price": 1.1012, "volume": 0.10, "magic": 123456,
        }],
    )
    assert result == {"matched": 1, "updated": 1}
    with command_db() as db:
        row = db.execute(
            "SELECT state,terminal_ticket,filled_volume FROM mt5_execution_commands WHERE command_id=?",
            (command_id,),
        ).fetchone()
    assert row["state"] == "EXECUTED"
    assert row["terminal_ticket"] == "close-deal-70022"
    assert row["filled_volume"] == pytest.approx(0.10)


@pytest.mark.parametrize(
    ("initial_state", "expected_state", "requires_reconciliation"),
    [
        ("QUEUED", "EXPIRED", False),
        ("DELIVERED", "UNKNOWN", True),
    ],
)
def test_legacy_management_commands_without_stable_identifier_are_quarantined(
    command_db, initial_state, expected_state, requires_reconciliation,
):
    now = datetime.now(timezone.utc).isoformat()
    with command_db() as db:
        db.execute(
            """INSERT INTO mt5_execution_commands
            (command_id,profile_id,signal_id,broker,account_id,server_name,
             command_type,position_ticket,close_volume,position_magic,position_comment,
             symbol,direction,volume,entry_price,max_entry_deviation,stop_loss,take_profit,
             risk_percent,risk_cash,estimated_margin,state,expires_at,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "legacy-management-command", "profile-a", "legacy-management-signal",
                "HEADWAY", "12345", "Headway-Demo", "CLOSE", "90031", 0.10,
                123456, "KQABCDEF1234", "EURUSD", "BUY", 0.10, 1.1010, 0.0,
                1.0990, 1.1030, 0.0, 0.0, 0.0, initial_state,
                (datetime.now(timezone.utc)+timedelta(minutes=2)).isoformat(), now, now,
            ),
        )

    commands.initialise_execution_command_schema()

    with command_db() as db:
        row = db.execute(
            "SELECT state,result_json FROM mt5_execution_commands WHERE command_id=?",
            ("legacy-management-command",),
        ).fetchone()
    assert row["state"] == expected_state
    assert json.loads(row["result_json"]).get("reconciliation_required", False) is requires_reconciliation



def test_expired_unknown_command_cannot_be_taken_over_by_another_terminal(
    command_db, demo_account, monkeypatch,
):
    command = commands.poll_demo_execution_commands(
        "profile-a", terminal_id="original-terminal",
    )["commands"][0]
    future = datetime.now(timezone.utc) + timedelta(minutes=15)
    monkeypatch.setattr(commands, "_now", lambda: future)

    # A delivered command whose response was lost is quarantined, not released.
    commands.poll_demo_execution_commands(
        "profile-a", terminal_id="original-terminal",
    )
    replacement = commands.poll_demo_execution_commands(
        "profile-a", terminal_id="replacement-terminal",
    )
    assert replacement["count"] == 0

    with pytest.raises(ValueError, match="leased to a different MT5 terminal"):
        commands.acknowledge_demo_execution_command(
            "profile-a", command["command_id"],
            terminal_id="replacement-terminal", outcome="UNKNOWN",
            reason="Replacement terminal must not resolve another terminal's lease.",
        )

    with command_db() as db:
        row = db.execute(
            "SELECT state,terminal_id,delivery_count FROM mt5_execution_commands WHERE command_id=?",
            (command["command_id"],),
        ).fetchone()
    assert row["state"] == "UNKNOWN"
    assert row["terminal_id"] == "original-terminal"
    assert row["delivery_count"] == 1
    status = commands.get_execution_command_reconciliation_status(
        "profile-a", broker="HEADWAY", account_id="12345",
        server_name="Headway-Demo",
    )
    assert status["status"] == "pending"
    assert status["unresolved_count"] == 1


def test_duplicate_management_deal_ticket_cannot_confirm_close_volume(command_db, demo_account):
    close_id = "abcdef0123456789abcdef0123456789"
    now = datetime.now(timezone.utc).isoformat()
    with command_db() as db:
        db.execute(
            "INSERT INTO mt5_execution_commands (command_id,profile_id,signal_id,broker,account_id,server_name,command_type,position_ticket,position_identifier,close_volume,position_magic,position_comment,symbol,direction,volume,entry_price,max_entry_deviation,stop_loss,take_profit,risk_percent,risk_cash,estimated_margin,state,expires_at,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (close_id,"profile-a","position:90001:"+close_id,"HEADWAY","12345","Headway-Demo","CLOSE","90001","90001",0.10,123456,"KQABCDEF0123","EURUSD","BUY",0.10,1.1010,0,1.0990,1.1030,0,0,0,"UNKNOWN",(datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat(),now,now),
        )
    repeated_deal = {
        "ticket": "deal-close-duplicate", "position_id": "90001",
        "comment": "KQABCDEF0123:" + close_id[:12],
        "entry": "OUT", "price": 1.1012, "volume": 0.06, "magic": 87654321,
    }
    result = commands.reconcile_demo_execution_commands(
        "profile-a", broker="HEADWAY", account_id="12345",
        server_name="Headway-Demo", positions=[],
        deals=[repeated_deal, dict(repeated_deal)],
    )
    assert result == {"matched": 0, "updated": 0}
    with command_db() as db:
        row = db.execute(
            "SELECT state FROM mt5_execution_commands WHERE command_id=?", (close_id,)
        ).fetchone()
    assert row["state"] == "UNKNOWN"


def test_partial_open_fill_remains_unknown_and_risk_reserved_until_full_volume(command_db, demo_account):
    command = commands.poll_demo_execution_commands(
        "profile-a", terminal_id="terminal-partial",
    )["commands"][0]
    partial_volume = float(command["volume"]) / 2
    acknowledgement = commands.acknowledge_demo_execution_command(
        "profile-a", command["command_id"], terminal_id="terminal-partial",
        outcome="EXECUTED", terminal_ticket="deal-partial",
        fill_price=1.1001, filled_volume=partial_volume, retcode=10010,
    )
    assert acknowledgement["state"] == "UNKNOWN"
    with command_db() as db:
        row = db.execute(
            "SELECT state,filled_volume FROM mt5_execution_commands WHERE command_id=?",
            (command["command_id"],),
        ).fetchone()
    assert row["state"] == "UNKNOWN"
    assert row["filled_volume"] == pytest.approx(partial_volume)

    reconciliation = commands.reconcile_demo_execution_commands(
        "profile-a", broker="HEADWAY", account_id="12345",
        server_name="Headway-Demo", positions=[],
        deals=[{
            "ticket": "deal-partial", "comment": "KITT:" + command["command_id"][:16],
            "entry": "IN", "price": 1.1001, "volume": partial_volume,
        }],
    )
    assert reconciliation == {"matched": 0, "updated": 0}
    with command_db() as db:
        state = db.execute(
            "SELECT state FROM mt5_execution_commands WHERE command_id=?",
            (command["command_id"],),
        ).fetchone()["state"]
    assert state == "UNKNOWN"


def _sizing_facts(demo_account):
    bridge = commands.get_bridge_status("profile-a")
    instrument = bridge["instruments"][0]
    signal = {
        "symbol": "EURUSD", "direction": "BUY",
        "entry_price": 1.1000, "stop_loss": 1.0990,
    }
    return signal, bridge, instrument


def test_risk_sizing_uses_executable_ask_for_buy_and_bid_for_sell(demo_account):
    signal, bridge, instrument = _sizing_facts(demo_account)
    buy = commands._size_from_snapshot(signal, bridge, instrument, 0.25)
    assert buy["sizing_entry_price"] == pytest.approx(1.1001)
    assert buy["volume"] == pytest.approx(0.22)
    assert buy["estimated_risk"] <= buy["risk_cash"]

    sell_signal = {**signal, "direction": "SELL", "stop_loss": 1.1010}
    sell = commands._size_from_snapshot(sell_signal, bridge, instrument, 0.25)
    assert sell["sizing_entry_price"] == pytest.approx(1.0999)
    assert sell["volume"] == pytest.approx(0.22)
    assert sell["estimated_risk"] <= sell["risk_cash"]


@pytest.mark.parametrize("risk_percent", [True, False, 0, -0.1, 0.51, float("nan"), float("inf")])
def test_risk_sizing_rejects_invalid_risk_budget(demo_account, risk_percent):
    signal, bridge, instrument = _sizing_facts(demo_account)
    with pytest.raises(ValueError, match="risk"):
        commands._size_from_snapshot(signal, bridge, instrument, risk_percent)


def test_risk_sizing_rejects_buy_stop_at_or_above_executable_ask(demo_account):
    signal, bridge, instrument = _sizing_facts(demo_account)
    signal["stop_loss"] = 1.1001
    with pytest.raises(ValueError, match="BUY stop loss"):
        commands._size_from_snapshot(signal, bridge, instrument, 0.25)


def test_risk_sizing_rejects_sell_stop_at_or_below_executable_bid(demo_account):
    signal, bridge, instrument = _sizing_facts(demo_account)
    signal.update({"direction": "SELL", "stop_loss": 1.0999})
    with pytest.raises(ValueError, match="SELL stop loss"):
        commands._size_from_snapshot(signal, bridge, instrument, 0.25)


def test_risk_sizing_rejects_stale_quote_and_symbol_mismatch(demo_account):
    signal, bridge, instrument = _sizing_facts(demo_account)
    with pytest.raises(ValueError, match="fresh usable MT5 quote"):
        commands._size_from_snapshot(signal, bridge, {**instrument, "quote_usable": False}, 0.25)
    with pytest.raises(ValueError, match="does not match"):
        commands._size_from_snapshot(signal, bridge, {**instrument, "symbol": "XAUUSD"}, 0.25)


def test_risk_sizing_rejects_minimum_volume_that_breaks_risk_budget(demo_account):
    signal, bridge, instrument = _sizing_facts(demo_account)
    signal["stop_loss"] = 1.09999
    with pytest.raises(ValueError, match="Minimum broker volume"):
        commands._size_from_snapshot(signal, {**bridge, "equity": 10.0}, instrument, 0.01)



def test_long_entry_respects_account_wide_quick_pending_risk_reservation(
    command_db, demo_account, monkeypatch,
):
    from app.services import long_trading_ownership as long_owner

    ownership = {
        "profile_id": "profile-a", "broker": "HEADWAY",
        "broker_account_id": "12345", "server_name": "Headway-Demo",
        "magic_number": 7654321, "comment_tag": "KL0123456789",
    }
    limits = {
        "risk_percent": 0.25, "max_positions": 3,
        "max_total_risk_percent": 1.0,
    }
    monkeypatch.setattr(long_owner, "get_long_trading_ownership", lambda profile_id: ownership)
    monkeypatch.setattr(long_owner, "read_long_trading_activation", lambda profile_id: {"enabled": True, "account_mode": "DEMO"})
    monkeypatch.setattr(long_owner, "read_long_trading_risk_limits", lambda profile_id: limits)
    monkeypatch.setattr(long_owner, "identify_long_positions", lambda profile_id, snapshot: {
        "ownership": ownership, "owned_positions": [], "owned_position_count": 0,
        "ownership_verified": True,
    })
    now = datetime.now(timezone.utc)
    with command_db() as db:
        db.execute("UPDATE live_bridge_signals SET owner_strategy='LONG' WHERE signal_id='signal-a'")
        db.execute("""
            INSERT INTO mt5_execution_commands (
                command_id,profile_id,signal_id,broker,account_id,server_name,
                command_type,owner_strategy,symbol,direction,volume,entry_price,
                max_entry_deviation,stop_loss,take_profit,risk_percent,risk_cash,
                estimated_margin,state,expires_at,created_at,updated_at
            ) VALUES (?,?,?,?,?,?,'OPEN','QUICK','EURUSD','BUY',0.30,1.1000,
                      0.0005,1.0990,1.1020,0.25,30,300,'UNKNOWN',?,?,?)
        """, (
            "quick-pending-risk", "profile-a", "quick-signal-pending",
            "HEADWAY", "12345", "Headway-Demo",
            (now + timedelta(minutes=1)).isoformat(),
            now.isoformat(), now.isoformat(),
        ))

    with pytest.raises(ValueError, match="ACCOUNT_WIDE_OPEN_RISK_LIMIT_EXCEEDED"):
        commands.queue_long_trading_entry("profile-a", "signal-a")

    with command_db() as db:
        long_count = db.execute("""
            SELECT COUNT(*) FROM mt5_execution_commands
            WHERE owner_strategy='LONG' AND command_type='OPEN'
        """).fetchone()[0]
    assert long_count == 0



def test_daily_loss_halts_queued_open_delivery_but_keeps_close_management_available(
    command_db, demo_account, monkeypatch,
):
    now = datetime.now(timezone.utc)
    future = (now + timedelta(minutes=2)).isoformat()
    with command_db() as db:
        db.execute("""
            INSERT INTO mt5_execution_commands (
                command_id,profile_id,signal_id,broker,account_id,server_name,
                command_type,position_ticket,close_volume,position_magic,position_comment,
                symbol,direction,volume,entry_price,max_entry_deviation,stop_loss,take_profit,
                risk_percent,risk_cash,estimated_margin,state,expires_at,created_at,updated_at
            ) VALUES (
                'queued-open-loss','profile-a','queued-open-loss','HEADWAY','12345','Headway-Demo',
                'OPEN',NULL,NULL,NULL,NULL,'EURUSD','BUY',0.22,1.1000,0.0005,1.0990,1.1020,
                0.25,25,220,'QUEUED',?,?,?
            )
        """, (future, now.isoformat(), now.isoformat()))
        db.execute("""
            INSERT INTO mt5_execution_commands (
                command_id,profile_id,signal_id,broker,account_id,server_name,
                command_type,position_ticket,close_volume,position_magic,position_comment,
                symbol,direction,volume,entry_price,max_entry_deviation,stop_loss,take_profit,
                risk_percent,risk_cash,estimated_margin,state,expires_at,created_at,updated_at
            ) VALUES (
                'queued-close-loss','profile-a','position:90001:close-loss','HEADWAY','12345','Headway-Demo',
                'CLOSE','90001',0.22,123456,'KQABCDEF1234','EURUSD','BUY',0.22,1.1000,0.0,
                1.0990,1.1020,0,0,0,'QUEUED',?,?,?
            )
        """, (future, now.isoformat(), now.isoformat()))

    monkeypatch.setattr(commands, "get_bridge_deal_history", lambda profile_id, limit=500, **kwargs: {
        "connected": True,
        "deals": [{
            "ticket": "daily-loss-deal",
            "time_msc": int(now.timestamp() * 1000),
            "profit": -60.0, "commission": -10.0, "swap": 0.0, "fee": -5.0,
        }],
        "deal_count": 1,
        "deal_history_truncated": False,
        "deal_history_audit_truncated": False,
        "deal_history_audit_lookback_hours": 2160,
    })

    result = commands.poll_demo_execution_commands(
        "profile-a", terminal_id="terminal-risk-guard",
    )
    assert result["open_entry_delivery_blocked"] is True
    assert result["account_wide_risk"]["daily_loss_r"] == pytest.approx(3.0)
    assert result["count"] == 1
    assert result["commands"][0]["command_type"] == "CLOSE"
    with command_db() as db:
        states = {
            row["command_id"]: row["state"]
            for row in db.execute(
                "SELECT command_id,state FROM mt5_execution_commands"
            ).fetchall()
        }
    assert states["queued-open-loss"] == "QUEUED"
    assert states["queued-close-loss"] == "DELIVERED"



def test_demo_position_management_can_replace_wrong_side_stop_with_safe_restoration(
    command_db, demo_account, monkeypatch,
):
    original = commands.get_bridge_status
    monkeypatch.setattr(commands, "get_bridge_status", lambda profile_id: {
        **original(profile_id),
        "positions": [{
            "ticket": "90001", "position_id": "90001", "symbol": "EURUSD",
            "direction": "BUY", "volume": 0.25, "price_open": 1.1000,
            "price_current": 1.1010, "stop_loss": 1.1020,
            "take_profit": 1.1030, "magic": 123456,
            "comment": "KITT:abcdef0123456789",
        }],
    })
    command = commands.queue_demo_position_management(
        "profile-a", action="MODIFY", position_ticket="90001",
        stop_loss=1.0990, take_profit=1.1030,
    )
    assert command["command_type"] == "MODIFY"
    assert command["state"] == "QUEUED"



def test_protective_stop_audit_blocks_new_entries_but_delivers_stop_repairs(
    command_db, demo_account, monkeypatch,
):
    from app.live import protective_stops

    monkeypatch.setattr(protective_stops, "audit_protective_stops", lambda *args, **kwargs: {
        "status": "attention_required", "complete": True,
        "repair_queued_count": 1,
        "blockers": ["PROTECTIVE_STOP_REPAIR_PENDING_BROKER_CONFIRMATION"],
        "findings": [{"ticket": "90001", "repair": "QUEUED"}],
    })
    now = datetime.now(timezone.utc)
    with command_db() as db:
        db.execute("""
            INSERT INTO mt5_execution_commands (
                command_id,profile_id,signal_id,broker,account_id,server_name,
                command_type,owner_strategy,position_ticket,position_identifier,
                position_magic,position_comment,symbol,direction,volume,entry_price,
                max_entry_deviation,stop_loss,take_profit,risk_percent,risk_cash,
                estimated_margin,state,expires_at,created_at,updated_at
            ) VALUES (
                'protective-repair','profile-a','position:90001:repair','HEADWAY',
                '12345','Headway-Demo','MODIFY','QUICK','90001','90001',
                123456,'KITT:abcdef0123456789','EURUSD','BUY',0.10,1.1000,
                0.0,1.0990,1.1030,0.0,0.0,0.0,'QUEUED',?,?,?
            )
        """, (
            (now + timedelta(minutes=2)).isoformat(),
            now.isoformat(), now.isoformat(),
        ))

    result = commands.poll_demo_execution_commands(
        "profile-a", terminal_id="terminal-stop-guard", limit=5,
    )
    assert result["open_entry_delivery_blocked"] is True
    assert result["protective_stop_audit"]["status"] == "attention_required"
    assert result["count"] == 1
    assert result["commands"][0]["command_type"] == "MODIFY"
    with command_db() as db:
        rows = db.execute(
            "SELECT command_type,state FROM mt5_execution_commands"
        ).fetchall()
    assert not any(row["command_type"] == "OPEN" for row in rows)
    assert next(row["state"] for row in rows if row["command_type"] == "MODIFY") == "DELIVERED"



def test_demo_position_management_rejects_off_tick_stop_prices(
    command_db, demo_account, monkeypatch,
):
    original = commands.get_bridge_status
    monkeypatch.setattr(commands, "get_bridge_status", lambda profile_id: {
        **original(profile_id),
        "positions": [{
            "ticket": "90001", "position_id": "90001", "symbol": "EURUSD",
            "direction": "BUY", "volume": 0.25, "price_open": 1.1000,
            "price_current": 1.1010, "stop_loss": 1.0990,
            "take_profit": 1.1030, "magic": 123456,
            "comment": "KITT:abcdef0123456789",
        }],
    })
    with pytest.raises(ValueError, match="broker tick size"):
        commands.queue_demo_position_management(
            "profile-a", action="MODIFY", position_ticket="90001",
            stop_loss=1.100505, take_profit=1.1030,
        )



def test_stored_real_quick_permission_is_revoked(command_db, monkeypatch):
    binding = {
        "broker": "HEADWAY",
        "account_id": "6475712",
        "server_name": "Headway-Live",
    }
    bridge = {
        "broker": "HEADWAY",
        "account_id": "6475712",
        "server": "Headway-Live",
        "account_trade_mode": "REAL",
        "account_snapshot_usable": True,
        "trading_allowed": True,
        "connected": True,
        "authenticated": True,
    }
    commands.initialise_live_quick_permission_schema()
    now = commands._now().isoformat()
    with command_db() as db:
        db.execute(
            """INSERT INTO live_quick_execution_permissions
               (profile_id, broker, account_id, server_name, armed, risk_percent, armed_at, updated_at)
               VALUES (?, ?, ?, ?, 1, 0.20, ?, ?)""",
            ("profile-a", "HEADWAY", "6475712", "Headway-Live", now, now),
        )
    monkeypatch.setattr(commands, "get_profile_broker", lambda *_: binding)
    monkeypatch.setattr(commands, "get_bridge_status", lambda *_: bridge)

    permission = commands.read_live_quick_execution_permission("profile-a")
    assert permission["armed"] is False
    assert permission["configured_armed"] is False
    with command_db() as db:
        row = db.execute(
            "SELECT armed FROM live_quick_execution_permissions WHERE profile_id=?",
            ("profile-a",),
        ).fetchone()
    assert row["armed"] == 0

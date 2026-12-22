from contextlib import contextmanager
import sqlite3

import pytest

from app.services import long_trading_ownership as ownership


@pytest.fixture
def long_db(tmp_path, monkeypatch):
    path = tmp_path / "long-activation.db"

    @contextmanager
    def connect():
        db = sqlite3.connect(path)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    monkeypatch.setattr(ownership, "get_connection", connect)
    binding = {
        "broker": "HEADWAY",
        "account_id": "demo-100",
        "server_name": "Headway-Demo",
    }
    bridge = {
        "profile_id": "profile-a",
        "connected": True,
        "authenticated": True,
        "broker": "HEADWAY",
        "account_id": "demo-100",
        "server": "Headway-Demo",
        "account_trade_mode": "DEMO",
        "account_snapshot_usable": True,
        "trading_allowed": True,
        "demo_entry_armed": True,
        "live_entry_capable": True,
        "live_long_entry_capable": True,
    }
    monkeypatch.setattr(ownership, "get_profile_broker", lambda profile_id: binding)
    monkeypatch.setattr(ownership, "get_bridge_status", lambda profile_id: bridge)
    ownership.initialise_long_trading_schema()
    ownership.bind_long_trading_account("profile-a")
    return binding, bridge


def test_long_demo_activation_is_persistent_and_account_bound(long_db, monkeypatch):
    schedules = []
    monkeypatch.setattr("app.services.research_scheduler.get_schedules", lambda: list(schedules))
    monkeypatch.setattr(
        "app.services.research_scheduler.configure_schedule",
        lambda symbol, timeframe, enabled, interval_minutes: schedules.append({
            "symbol": symbol, "timeframe": timeframe, "enabled": enabled,
            "interval_minutes": interval_minutes,
        }),
    )
    activation = ownership.set_long_trading_activation("profile-a", enabled=True)
    assert activation["enabled"] is True
    assert activation["account_mode"] == "DEMO"
    readback = ownership.read_long_trading_activation("profile-a")
    assert readback["enabled"] is True
    disabled = ownership.set_long_trading_activation("profile-a", enabled=False)
    assert disabled["enabled"] is False


def test_long_demo_activation_requires_authenticated_ea_switch(long_db):
    _, bridge = long_db
    bridge["demo_entry_armed"] = False
    with pytest.raises(ValueError, match="EA Demo entry switch"):
        ownership.set_long_trading_activation("profile-a", enabled=True)


def test_long_real_activation_requires_its_separate_permission(long_db):
    _, bridge = long_db
    bridge["account_trade_mode"] = "REAL"
    bridge["server"] = "Headway-Live"
    bridge["account_id"] = "live-100"
    bridge["profile_id"] = "profile-a"
    binding = ownership.get_profile_broker("profile-a")
    binding["account_id"] = "live-100"
    binding["server_name"] = "Headway-Live"
    with ownership.get_connection() as db:
        db.execute("UPDATE long_trading_account_ownership SET broker_account_id='live-100',server_name='Headway-Live'")
    with pytest.raises(ValueError, match="REAL Long activation requires its own explicitly armed account-bound permission"):
        ownership.set_long_trading_activation("profile-a", enabled=True)


def test_long_demo_runtime_pauses_during_disconnect_and_resumes_after_same_account_reconnect(
    long_db, monkeypatch,
):
    _, bridge = long_db
    monkeypatch.setattr("app.services.research_scheduler.get_schedules", lambda: [{"symbol": "XAUUSD", "timeframe": "M15", "enabled": True}])
    monkeypatch.setattr(
        "app.services.research_scheduler.configure_schedule",
        lambda *args, **kwargs: None,
    )

    started = ownership.set_long_trading_activation("profile-a", enabled=True)
    assert started["enabled"] is True

    # A transient terminal disconnect pauses runtime without deleting its
    # persisted activation or immutable broker ownership.
    bridge.update({
        "connected": False,
        "authenticated": False,
        "trading_allowed": False,
        "account_snapshot_usable": False,
    })
    paused = ownership.read_long_trading_activation("profile-a")
    assert paused["enabled"] is False
    assert paused["configured_enabled"] is True
    assert "paused" in paused["reason"].lower()

    # The same authenticated broker/account/server heartbeat restores runtime.
    bridge.update({
        "connected": True,
        "authenticated": True,
        "trading_allowed": True,
        "account_snapshot_usable": True,
    })
    resumed = ownership.read_long_trading_activation("profile-a")
    assert resumed["enabled"] is True
    assert resumed["configured_enabled"] is True
    assert resumed["broker_account_id"] == "demo-100"



def test_stored_real_long_permission_is_valid_only_on_matching_real_account(long_db):
    binding, bridge = long_db
    binding.update({"account_id": "live-100", "server_name": "Headway-Live"})
    bridge.update({
        "account_id": "live-100",
        "server": "Headway-Live",
        "account_trade_mode": "REAL",
    })
    with ownership.get_connection() as db:
        db.execute(
            """INSERT INTO live_long_execution_permissions
               (profile_id,broker,account_id,server_name,armed,risk_percent,armed_at,updated_at)
               VALUES (?,?,?,?,1,0.20,'now','now')""",
            ("profile-a", "HEADWAY", "live-100", "Headway-Live"),
        )

    permission = ownership.read_live_long_execution_permission("profile-a")
    assert permission["armed"] is True
    assert permission["configured_armed"] is True
    assert permission["terminal_ready"] is True

    # A mode/account mismatch revokes the stored permission instead of carrying
    # it across to another MT5 account mode.
    bridge.update({"account_trade_mode": "DEMO", "server": "Headway-Demo"})
    permission = ownership.read_live_long_execution_permission("profile-a")
    assert permission["armed"] is False
    assert permission["configured_armed"] is False
    with ownership.get_connection() as db:
        row = db.execute(
            "SELECT armed FROM live_long_execution_permissions WHERE profile_id='profile-a'"
        ).fetchone()
    assert row["armed"] == 0


def test_live_long_permission_can_be_armed_only_on_verified_real_terminal(long_db):
    binding, bridge = long_db
    binding.update({"account_id": "live-200", "server_name": "Headway-Live"})
    bridge.update({
        "account_id": "live-200",
        "server": "Headway-Live",
        "account_trade_mode": "REAL",
    })
    permission = ownership.arm_live_long_execution(
        "profile-a", armed=True, risk_percent=0.20
    )
    assert permission["armed"] is True
    assert permission["risk_percent"] == pytest.approx(0.20)
    assert ownership.read_live_long_execution_permission("profile-a")["armed"] is True


def test_disabling_long_expires_undelivered_entries_but_quarantines_delivered_ones(long_db):
    binding, bridge = long_db
    with ownership.get_connection() as db:
        db.execute("""
            CREATE TABLE mt5_execution_commands (
                command_id TEXT PRIMARY KEY, profile_id TEXT, owner_strategy TEXT,
                command_type TEXT, state TEXT, updated_at TEXT, result_json TEXT
            )
        """)
        db.executemany(
            """INSERT INTO mt5_execution_commands
               (command_id,profile_id,owner_strategy,command_type,state,updated_at,result_json)
               VALUES (?,?,?,?,?,?,?)""",
            [
                ("queued-open","profile-a","LONG","OPEN","QUEUED","old","{}"),
                ("delivered-open","profile-a","LONG","OPEN","DELIVERED","old","{}"),
                ("queued-close","profile-a","LONG","CLOSE","QUEUED","old","{}"),
                ("queued-modify","profile-a","LONG","MODIFY","QUEUED","old","{}"),
            ],
        )

    disabled = ownership.set_long_trading_activation("profile-a", enabled=False)
    assert disabled["enabled"] is False
    with ownership.get_connection() as db:
        states = {
            row["command_id"]: (row["state"], row["result_json"])
            for row in db.execute(
                "SELECT command_id,state,result_json FROM mt5_execution_commands"
            ).fetchall()
        }
    assert states["queued-open"][0] == "EXPIRED"
    assert "disabled before broker delivery" in states["queued-open"][1]
    assert states["delivered-open"][0] == "UNKNOWN"
    assert "reconciliation_required" in states["delivered-open"][1]
    # Existing-position protection and closure commands are deliberately not
    # cancelled when new Long entries are disabled.
    assert states["queued-close"][0] == "QUEUED"
    assert states["queued-modify"][0] == "QUEUED"

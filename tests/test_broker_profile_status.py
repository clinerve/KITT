"""Regression tests for broker profile status derived from MT5 bridge telemetry."""

from app.db import database
from app.live import bridge as bridge_module
from app.live.accounts import (
    bind_profile_broker,
    get_profile_broker,
    initialise_broker_profile_schema,
    unbind_profile_broker,
    get_profile_broker_binding,
)


def _bridge_status(**overrides):
    status = {
        "status": "CONNECTED",
        "connected": True,
        "authenticated": True,
        "heartbeat_age_seconds": 4.5,
        "account_snapshot_usable": True,
        "account_trade_mode": "DEMO",
        "order_submission_enabled": False,
    }
    status.update(overrides)
    return status


def test_profile_status_reports_authenticated_mt5_bridge_as_connected(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "broker-status.db")
    initialise_broker_profile_schema()
    monkeypatch.setattr(
        bridge_module, "get_bridge_status",
        lambda profile_id: _bridge_status(),
    )

    binding = bind_profile_broker(
        "status-connected", "HEADWAY", "6475712", server_name="Headway-Demo",
    )

    assert binding["connection_status"] == "CONNECTED"
    assert binding["connected"] is True
    assert binding["authenticated"] is True
    assert binding["bridge_status"] == "CONNECTED"
    assert binding["bridge_transport"] == "MT5"
    assert binding["account_snapshot_usable"] is True
    assert binding["account_trade_mode"] == "DEMO"
    assert binding["provider_adapter_status"] == "NOT_IMPLEMENTED"
    assert binding["order_submission_enabled"] is False
    assert get_profile_broker("status-connected")["connected"] is True


def test_profile_status_does_not_report_stale_heartbeat_as_connected(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "broker-stale.db")
    initialise_broker_profile_schema()
    monkeypatch.setattr(
        bridge_module, "get_bridge_status",
        lambda profile_id: _bridge_status(
            status="STALE_OR_DISCONNECTED",
            connected=False,
            authenticated=False,
            heartbeat_age_seconds=120.0,
            account_snapshot_usable=False,
        ),
    )

    bind_profile_broker(
        "status-stale", "HEADWAY", "6475712", server_name="Headway-Demo",
    )
    binding = get_profile_broker("status-stale")

    assert binding["connection_status"] == "NOT_CONNECTED"
    assert binding["connected"] is False
    assert binding["bridge_status"] == "STALE_OR_DISCONNECTED"
    assert binding["account_snapshot_usable"] is False
    assert binding["order_submission_enabled"] is False


def test_profile_status_surfaces_binding_mismatch_as_error(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "broker-mismatch.db")
    initialise_broker_profile_schema()
    monkeypatch.setattr(
        bridge_module, "get_bridge_status",
        lambda profile_id: _bridge_status(
            status="PROFILE_BINDING_MISMATCH",
            connected=False,
            authenticated=False,
            account_snapshot_usable=False,
        ),
    )

    bind_profile_broker(
        "status-mismatch", "HEADWAY", "6475712", server_name="Headway-Demo",
    )
    binding = get_profile_broker("status-mismatch")

    assert binding["connection_status"] == "ERROR"
    assert binding["connected"] is False
    assert binding["bridge_status"] == "PROFILE_BINDING_MISMATCH"
    assert binding["order_submission_enabled"] is False


def test_unconfigured_profile_does_not_claim_bridge_connection(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "broker-unconfigured.db")
    initialise_broker_profile_schema()
    monkeypatch.setattr(
        bridge_module, "get_bridge_status",
        lambda profile_id: (_ for _ in ()).throw(AssertionError("bridge must not be queried")),
    )

    binding = get_profile_broker("not-configured")

    assert binding["connection_status"] == "NOT_CONFIGURED"
    assert binding["connected"] is False
    assert binding["order_submission_enabled"] is False


def _switch_ready_bridge(**overrides):
    status = _bridge_status(
        broker="HEADWAY", account_id="6475712", server="Headway-Demo",
        terminal_id="terminal-instance-123456789", positions=[],
        positions_snapshot_present=True, positions_truncated=False, trading_allowed=False,
    )
    status.update(overrides)
    return status


def test_account_switch_requires_fresh_flat_terminal_with_algo_trading_disabled(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "broker-switch-safe.db")
    initialise_broker_profile_schema()
    bind_profile_broker(
        "switch-safe", "HEADWAY", "6475712", server_name="Headway-Demo",
        terminal_id="terminal-instance-123456789",
    )
    monkeypatch.setattr(bridge_module, "get_bridge_status", lambda profile_id: _switch_ready_bridge())

    result = unbind_profile_broker("switch-safe")

    assert result["broker"] is None
    assert result["connection_status"] == "NOT_CONFIGURED"


def test_account_switch_refuses_open_positions_and_preserves_binding(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "broker-switch-open.db")
    initialise_broker_profile_schema()
    bind_profile_broker(
        "switch-open", "HEADWAY", "6475712", server_name="Headway-Demo",
        terminal_id="terminal-instance-123456789",
    )
    monkeypatch.setattr(
        bridge_module, "get_bridge_status",
        lambda profile_id: _switch_ready_bridge(positions=[{"ticket": "12345"}]),
    )

    import pytest
    with pytest.raises(ValueError, match="close or safely manage every open broker position"):
        unbind_profile_broker("switch-open")
    assert get_profile_broker_binding("switch-open")["account_id"] == "6475712"


def test_account_switch_requires_algo_trading_disabled(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "broker-switch-algo.db")
    initialise_broker_profile_schema()
    bind_profile_broker(
        "switch-algo", "HEADWAY", "6475712", server_name="Headway-Demo",
        terminal_id="terminal-instance-123456789",
    )
    monkeypatch.setattr(
        bridge_module, "get_bridge_status",
        lambda profile_id: _switch_ready_bridge(trading_allowed=True),
    )

    import pytest
    with pytest.raises(ValueError, match="disable MT5 Algo Trading first"):
        unbind_profile_broker("switch-algo")
    assert get_profile_broker_binding("switch-algo")["account_id"] == "6475712"


def test_account_switch_refuses_incomplete_position_snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "broker-switch-incomplete.db")
    initialise_broker_profile_schema()
    bind_profile_broker(
        "switch-incomplete", "HEADWAY", "6475712", server_name="Headway-Demo",
        terminal_id="terminal-instance-123456789",
    )
    monkeypatch.setattr(
        bridge_module, "get_bridge_status",
        lambda profile_id: _switch_ready_bridge(positions_truncated=True),
    )

    import pytest
    with pytest.raises(ValueError, match="open-position snapshot is incomplete"):
        unbind_profile_broker("switch-incomplete")
    assert get_profile_broker_binding("switch-incomplete")["account_id"] == "6475712"


def test_account_switch_refuses_unresolved_execution_commands(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "broker-switch-command.db")
    initialise_broker_profile_schema()
    bind_profile_broker(
        "switch-command", "HEADWAY", "6475712", server_name="Headway-Demo",
        terminal_id="terminal-instance-123456789",
    )
    with database.get_connection() as db:
        db.execute("""CREATE TABLE mt5_execution_commands (
            profile_id TEXT NOT NULL, state TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT '', result_json TEXT NOT NULL DEFAULT '{}'
        )""")
        db.execute(
            "INSERT INTO mt5_execution_commands(profile_id,state) VALUES (?, 'UNKNOWN')",
            ("switch-command",),
        )
    monkeypatch.setattr(bridge_module, "get_bridge_status", lambda profile_id: _switch_ready_bridge())

    import pytest
    with pytest.raises(ValueError, match="outstanding or uncertain MT5 commands"):
        unbind_profile_broker("switch-command")
    assert get_profile_broker_binding("switch-command")["account_id"] == "6475712"


def test_bridge_status_preserves_authenticated_account_trade_mode(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from app.live.bridge import initialise_live_bridge_schema

    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "broker-mode.db")
    initialise_broker_profile_schema()
    initialise_live_bridge_schema()
    bind_profile_broker(
        "mode-status", "HEADWAY", "6475712", server_name="Headway-Demo",
        terminal_id="terminal-instance-123456789",
    )
    with database.get_connection() as db:
        db.execute(
            """INSERT INTO live_bridge_heartbeats (
                profile_id, broker, account_id, terminal_id, terminal_connected,
                authenticated, trading_allowed, account_currency, balance, equity,
                leverage, used_margin, free_margin, account_trade_mode, server,
                platform, last_seen_at, instruments_json
            ) VALUES (?, ?, ?, ?, 1, 1, 0, 'USD', 1000, 1000, 100, 0, 1000,
                      'REAL', 'Headway-Demo', 'MT5', ?, '{}')""",
            ("mode-status", "HEADWAY", "6475712", "terminal-instance-123456789",
             datetime.now(timezone.utc).isoformat()),
        )

    status = bridge_module.get_bridge_status("mode-status")

    assert status["connected"] is True
    assert status["account_trade_mode"] == "REAL"
    assert status["order_submission_enabled"] is False

from pathlib import Path

from app.live import execution_commands


def test_real_mt5_account_never_passes_backend_execution_gate(monkeypatch):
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

    monkeypatch.setattr(
        execution_commands, "read_live_quick_execution_permission",
        lambda *_args, **_kwargs: {"armed": True},
    )

    assert execution_commands._live_terminal(binding, bridge) is False
    assert execution_commands._position_management_terminal(
        "default", binding, bridge
    ) is False
    assert execution_commands._execution_terminal(
        "default", binding, bridge
    ) is False


def test_verified_demo_mt5_account_remains_eligible_for_execution(monkeypatch):
    binding = {
        "broker": "HEADWAY",
        "account_id": "6475712",
        "server_name": "Headway-Demo",
    }
    bridge = {
        "broker": "HEADWAY",
        "account_id": "6475712",
        "server": "Headway-Demo",
        "account_trade_mode": "DEMO",
        "account_snapshot_usable": True,
        "trading_allowed": True,
        "connected": True,
        "authenticated": True,
    }
    monkeypatch.setattr(execution_commands, "_matching_terminal", lambda *_: True)

    assert execution_commands._demo_terminal(binding, bridge) is True
    assert execution_commands._position_management_terminal(
        "default", binding, bridge
    ) is True
    assert execution_commands._execution_terminal(
        "default", binding, bridge
    ) is True


def test_mql5_terminal_boundary_has_no_real_account_order_path():
    source = (
        Path(execution_commands.__file__).resolve().parents[2]
        / "bridge_agent"
        / "mql5"
        / "KITT_DemoExecution.mqh"
    ).read_text(encoding="utf-8")

    assert "ACCOUNT_TRADE_MODE_REAL" not in source
    assert "live_ok" not in source
    assert "return demo_account && account_identity && terminal_ready;" in source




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
    execution_commands.initialise_live_quick_permission_schema()
    now = execution_commands._now().isoformat()
    with command_db() as db:
        db.execute(
            """INSERT INTO live_quick_execution_permissions
               (profile_id, broker, account_id, server_name, armed, risk_percent, armed_at, updated_at)
               VALUES (?, ?, ?, ?, 1, 0.20, ?, ?)""",
            ("default", "HEADWAY", "6475712", "Headway-Live", now, now),
        )
    monkeypatch.setattr(execution_commands, "get_profile_broker", lambda *_: binding)
    monkeypatch.setattr(execution_commands, "get_bridge_status", lambda *_: bridge)

    permission = execution_commands.read_live_quick_execution_permission("default")
    assert permission["armed"] is False
    assert permission["configured_armed"] is False
    with command_db() as db:
        row = db.execute(
            "SELECT armed FROM live_quick_execution_permissions WHERE profile_id=?",
            ("default",),
        ).fetchone()
    assert row["armed"] == 0


from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DATABASE_PATH = ROOT / "storage" / "kitt.db"

VALID_MODES = {
    "MONITOR_ONLY",
    "AUTONOMOUS_DEMO",
}


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def connection():
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)

    db = sqlite3.connect(
        str(DATABASE_PATH),
        timeout=20,
    )
    db.row_factory = sqlite3.Row
    return db


def initialise_control_schema():
    with connection() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS kitt_trading_control (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                mode TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                reason TEXT,
                updated_at TEXT NOT NULL
            )
            """
        )

        db.execute(
            """
            INSERT OR IGNORE INTO kitt_trading_control (
                id, mode, enabled, reason, updated_at
            )
            VALUES (
                1, 'MONITOR_ONLY', 1,
                'Default safe operating mode', ?
            )
            """,
            (now_iso(),),
        )
        db.commit()


def get_control():
    initialise_control_schema()

    with connection() as db:
        row = db.execute(
            """
            SELECT * FROM kitt_trading_control
            WHERE id = 1
            """
        ).fetchone()

    return dict(row)


def set_control(
    mode: str,
    reason: str = "User configuration",
):
    mode = mode.upper()

    if mode not in VALID_MODES:
        raise ValueError("Invalid KITT operating mode.")

    initialise_control_schema()

    with connection() as db:
        db.execute(
            """
            UPDATE kitt_trading_control
            SET mode = ?,
                enabled = 1,
                reason = ?,
                updated_at = ?
            WHERE id = 1
            """,
            (mode, reason[:250], now_iso()),
        )
        db.commit()

    return get_control()


def disable_autonomous_demo(
    reason: str = "Autonomous demo mode disabled",
):
    return set_control(
        "MONITOR_ONLY",
        reason,
    )


def autonomous_demo_allowed():
    control = get_control()

    return (
        control["enabled"] == 1
        and control["mode"] == "AUTONOMOUS_DEMO"
    )



def initialise_environment_schema():
    with connection() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS kitt_environment_control (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                selected_environment TEXT NOT NULL,
                reason TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        db.execute(
            """
            INSERT OR IGNORE INTO kitt_environment_control (
                id, selected_environment, reason, updated_at
            ) VALUES (1, 'DEMO', 'Safe default environment', ?)
            """,
            (now_iso(),),
        )
        db.commit()


def select_account_environment(environment: str, reason: str = "User selection"):
    """Persist DEMO or LIVE selection without treating selection as connection or permission."""
    if not isinstance(environment, str):
        raise ValueError("Environment must be DEMO or LIVE.")
    environment = environment.strip().upper()
    if environment not in {"DEMO", "LIVE"}:
        raise ValueError("Environment must be DEMO or LIVE.")

    initialise_environment_schema()
    with connection() as db:
        db.execute(
            """
            UPDATE kitt_environment_control
            SET selected_environment = ?,
                reason = ?,
                updated_at = ?
            WHERE id = 1
            """,
            (environment, str(reason)[:250], now_iso()),
        )
        db.commit()
    return list_account_environments()


def list_account_environments():
    """Describe the shared account interface without implying a live connection."""
    initialise_environment_schema()
    with connection() as db:
        row = db.execute(
            "SELECT selected_environment FROM kitt_environment_control WHERE id = 1"
        ).fetchone()
    selected_environment = row["selected_environment"] if row else "DEMO"
    if selected_environment not in {"DEMO", "LIVE"}:
        selected_environment = "DEMO"

    return {
        "selected_environment": selected_environment,
        "environments": [
            {
                "id": "DEMO",
                "label": "Demo",
                "available": True,
                "selectable": True,
                "connection_status": "INTERNAL",
                "account_type": "VIRTUAL",
                "capabilities": [
                    "account_overview",
                    "positions",
                    "history",
                    "risk_controls",
                    "performance",
                ],
                "broker_orders_enabled": False,
            },
            {
                "id": "LIVE",
                "label": "Live",
                "available": True,
                "selectable": True,
                "connection_status": "NOT_CONNECTED",
                "account_type": "REAL_BROKER_ACCOUNT",
                "trading_capability_enabled": True,
                "execution_ready": False,
                "capabilities": [
                    "broker_selection",
                    "bridge_pairing",
                    "market_data",
                    "live_preflight",
                    "account_overview_pending_adapter",
                    "positions_pending_adapter",
                    "history_pending_adapter",
                    "risk_controls_pending_adapter",
                    "order_submission_pending_adapter",
                ],
                "broker_orders_enabled": False,
                "reason": (
                    "LIVE mode is enabled and selectable. Select one Exness or Headway "
                    "account to configure the profile. Real orders remain blocked until "
                    "a broker execution adapter, authenticated account verification, "
                    "live risk gates and reconciliation are implemented and validated."
                ),
            },
        ],
        "shared_intelligence": True,
        "account_data_isolated": True,
    }

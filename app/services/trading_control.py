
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



def list_account_environments():
    """Describe the shared account interface without implying a live connection."""
    return {
        "selected_environment": "DEMO",
        "environments": [
            {
                "id": "DEMO",
                "label": "Demo",
                "available": True,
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
                "available": False,
                "connection_status": "NOT_CONNECTED",
                "account_type": "REAL_ACCOUNT_PLACEHOLDER",
                "capabilities": [
                    "account_overview_placeholder",
                    "positions_placeholder",
                    "history_placeholder",
                    "risk_controls_placeholder",
                    "performance_placeholder",
                ],
                "broker_orders_enabled": False,
                "reason": "Live account integration is not connected or implemented.",
            },
        ],
        "shared_intelligence": True,
        "account_data_isolated": True,
    }

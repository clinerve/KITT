from __future__ import annotations

import math
import sqlite3
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DATABASE_PATH = ROOT / "storage" / "kitt.db"

DEFAULT_PROFILE = {
    "quantity": 0.01,
    "quantity_unit": "LOTS",
    "leverage": 1,
    "max_concurrent_positions": 1,
    "max_setups_per_cycle": 5,
    "enabled": False,
}


def _connect() -> sqlite3.Connection:
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(DATABASE_PATH), timeout=20)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA busy_timeout = 20000")
    return db


def initialise_schema() -> None:
    with _connect() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS kitt_demo_sizing_profiles (
                account_id TEXT PRIMARY KEY,
                quantity REAL NOT NULL,
                leverage INTEGER NOT NULL,
                max_concurrent_positions INTEGER NOT NULL,
                max_setups_per_cycle INTEGER NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(account_id) REFERENCES kitt_demo_accounts(id)
            )
            """
        )


def _account(account_id: str) -> dict[str, Any]:
    if not account_id or not str(account_id).strip():
        raise ValueError("A demo account ID is required.")

    # Import lazily to avoid coupling the account service to this profile module.
    from app.services.demo_account import get_account

    account = get_account(account_id)
    if not account or not account["enabled"]:
        raise ValueError("An active demo account is required.")
    return account


def get_profile(account_id: str) -> dict[str, Any]:
    from app.services.demo_account import now_iso

    account = _account(account_id)
    initialise_schema()

    with _connect() as db:
        row = db.execute(
            "SELECT * FROM kitt_demo_sizing_profiles WHERE account_id = ?",
            (account_id,),
        ).fetchone()
        if row is None:
            timestamp = now_iso()
            db.execute(
                """
                INSERT INTO kitt_demo_sizing_profiles (
                    account_id, quantity, leverage,
                    max_concurrent_positions, max_setups_per_cycle,
                    enabled, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    account_id,
                    DEFAULT_PROFILE["quantity"],
                    min(DEFAULT_PROFILE["leverage"], int(account.get("leverage_ceiling", DEFAULT_PROFILE["leverage"]))),
                    DEFAULT_PROFILE["max_concurrent_positions"],
                    DEFAULT_PROFILE["max_setups_per_cycle"],
                    timestamp,
                    timestamp,
                ),
            )
            row = db.execute(
                "SELECT * FROM kitt_demo_sizing_profiles WHERE account_id = ?",
                (account_id,),
            ).fetchone()

    result = dict(row)
    result["enabled"] = bool(result["enabled"])
    result["quantity_unit"] = "LOTS"
    result["environment"] = "DEMO"
    result["automatic_dispatch_enabled"] = False
    return result


def save_profile(
    account_id: str,
    quantity: float,
    leverage: int,
    max_concurrent_positions: int = 1,
    max_setups_per_cycle: int = 5,
    enabled: bool = False,
) -> dict[str, Any]:
    from app.services.demo_account import now_iso

    account = _account(account_id)
    try:
        quantity = float(quantity)
    except (TypeError, ValueError):
        raise ValueError("Quantity must be a finite number between 0.01 and 1.0.")

    if not math.isfinite(quantity) or not 0.01 <= quantity <= 1.0:
        raise ValueError("Quantity must be a finite number between 0.01 and 1.0.")
    if isinstance(leverage, bool) or not isinstance(leverage, int) or not 1 <= leverage <= min(1000, int(account.get("leverage_ceiling", DEFAULT_PROFILE["leverage"]))):
        raise ValueError("Leverage must be between 1 and the account's demo leverage ceiling.")
    if isinstance(max_concurrent_positions, bool) or not isinstance(max_concurrent_positions, int) or not 1 <= max_concurrent_positions <= 5:
        raise ValueError("Maximum concurrent positions must be between 1 and 5.")
    if isinstance(max_setups_per_cycle, bool) or not isinstance(max_setups_per_cycle, int) or not 1 <= max_setups_per_cycle <= 20:
        raise ValueError("Maximum setups per cycle must be between 1 and 20.")
    if not isinstance(enabled, bool):
        raise ValueError("Profile enabled must be a boolean.")

    initialise_schema()
    timestamp = now_iso()
    with _connect() as db:
        db.execute(
            """
            INSERT INTO kitt_demo_sizing_profiles (
                account_id, quantity, leverage,
                max_concurrent_positions, max_setups_per_cycle,
                enabled, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(account_id) DO UPDATE SET
                quantity = excluded.quantity,
                leverage = excluded.leverage,
                max_concurrent_positions = excluded.max_concurrent_positions,
                max_setups_per_cycle = excluded.max_setups_per_cycle,
                enabled = excluded.enabled,
                updated_at = excluded.updated_at
            """,
            (
                account_id, quantity, leverage,
                max_concurrent_positions, max_setups_per_cycle,
                int(enabled), timestamp, timestamp,
            ),
        )
    return get_profile(account_id)

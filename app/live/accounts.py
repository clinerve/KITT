"""Per-profile broker selection with a strict one-account binding.

This module stores provider/account identity only. It never stores passwords,
API secrets, investor passwords, or terminal credentials, and selection does
not imply that a broker session is connected.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.db.database import get_connection

SUPPORTED_BROKERS = frozenset({"EXNESS", "HEADWAY"})
DEFAULT_PROFILE_ID = "default"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def initialise_broker_profile_schema() -> None:
    with get_connection() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS live_broker_profiles (
                profile_id TEXT PRIMARY KEY,
                broker TEXT NOT NULL CHECK (broker IN ('EXNESS', 'HEADWAY')),
                account_id TEXT NOT NULL,
                connection_status TEXT NOT NULL DEFAULT 'NOT_CONNECTED'
                    CHECK (connection_status IN ('NOT_CONNECTED', 'CONNECTED', 'ERROR')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )


def list_broker_options() -> dict:
    return {
        "brokers": [
            {
                "id": "EXNESS",
                "label": "Exness",
                "adapter_status": "NOT_IMPLEMENTED",
                "connection_status": "NOT_CONNECTED",
                "available_for_selection": True,
            },
            {
                "id": "HEADWAY",
                "label": "Headway",
                "adapter_status": "NOT_IMPLEMENTED",
                "connection_status": "NOT_CONNECTED",
                "available_for_selection": True,
            },
        ],
        "selection_policy": "Exactly one broker account may be bound to each profile.",
        "credential_storage": "No broker credentials are stored by this selector.",
    }


def get_profile_broker(profile_id: str = DEFAULT_PROFILE_ID) -> dict:
    initialise_broker_profile_schema()
    with get_connection() as db:
        row = db.execute(
            "SELECT profile_id, broker, account_id, connection_status, created_at, updated_at "
            "FROM live_broker_profiles WHERE profile_id = ?",
            (profile_id,),
        ).fetchone()
    if row is None:
        return {
            "profile_id": profile_id,
            "broker": None,
            "account_id": None,
            "connection_status": "NOT_CONFIGURED",
            "connected": False,
            "order_submission_enabled": False,
        }
    result = dict(row)
    result["connected"] = False
    result["order_submission_enabled"] = False
    result["adapter_status"] = "NOT_IMPLEMENTED"
    return result


def bind_profile_broker(
    profile_id: str,
    broker: str,
    account_id: str,
    replace_existing: bool = False,
) -> dict:
    profile_id = profile_id.strip()
    broker = broker.strip().upper()
    account_id = account_id.strip()
    if not profile_id or len(profile_id) > 80:
        raise ValueError("Profile ID must contain 1 to 80 characters.")
    if broker not in SUPPORTED_BROKERS:
        raise ValueError("Broker must be EXNESS or HEADWAY.")
    if not account_id or len(account_id) > 120:
        raise ValueError("A valid broker account ID is required.")

    initialise_broker_profile_schema()
    now = _now()
    with get_connection() as db:
        current = db.execute(
            "SELECT broker, account_id FROM live_broker_profiles WHERE profile_id = ?",
            (profile_id,),
        ).fetchone()
        if current is not None:
            same_binding = (
                current["broker"] == broker and current["account_id"] == account_id
            )
            if not same_binding and not replace_existing:
                raise ValueError(
                    "This profile already has one broker account bound. "
                    "Set replace_existing=true to explicitly replace it."
                )
            if same_binding:
                db.execute(
                    "UPDATE live_broker_profiles SET updated_at = ? WHERE profile_id = ?",
                    (now, profile_id),
                )
            else:
                db.execute(
                    """UPDATE live_broker_profiles
                       SET broker = ?, account_id = ?, connection_status = 'NOT_CONNECTED', updated_at = ?
                       WHERE profile_id = ?""",
                    (broker, account_id, now, profile_id),
                )
        else:
            db.execute(
                """INSERT INTO live_broker_profiles
                   (profile_id, broker, account_id, connection_status, created_at, updated_at)
                   VALUES (?, ?, ?, 'NOT_CONNECTED', ?, ?)""",
                (profile_id, broker, account_id, now, now),
            )
    return get_profile_broker(profile_id)


def unbind_profile_broker(profile_id: str) -> dict:
    initialise_broker_profile_schema()
    with get_connection() as db:
        db.execute(
            "DELETE FROM live_broker_profiles WHERE profile_id = ?",
            (profile_id,),
        )
    return get_profile_broker(profile_id)

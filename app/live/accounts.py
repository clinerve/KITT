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
                server_name TEXT,
                connection_status TEXT NOT NULL DEFAULT 'NOT_CONNECTED'
                    CHECK (connection_status IN ('NOT_CONNECTED', 'CONNECTED', 'ERROR')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        columns = {row["name"] for row in db.execute("PRAGMA table_info(live_broker_profiles)").fetchall()}
        if "server_name" not in columns:
            db.execute("ALTER TABLE live_broker_profiles ADD COLUMN server_name TEXT")
        if "live_execution_enabled" not in columns:
            db.execute("ALTER TABLE live_broker_profiles ADD COLUMN live_execution_enabled INTEGER NOT NULL DEFAULT 0")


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
            "SELECT profile_id, broker, account_id, server_name, connection_status, live_execution_enabled, created_at, updated_at "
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
            "live_execution_enabled": False,
        }
    result = dict(row)
    result["connected"] = False
    result["order_submission_enabled"] = False
    result["live_execution_enabled"] = bool(result.get("live_execution_enabled", 0))
    result["adapter_status"] = "NOT_IMPLEMENTED"
    return result


def bind_profile_broker(
    profile_id: str,
    broker: str,
    account_id: str,
    replace_existing: bool = False,
    server_name: str | None = None,
) -> dict:
    profile_id = profile_id.strip()
    broker = broker.strip().upper()
    account_id = account_id.strip()
    server_name = str(server_name or "").strip() or None
    if server_name is not None and len(server_name) > 120:
        raise ValueError("Broker server name must be 120 characters or fewer.")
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
            "SELECT broker, account_id, server_name FROM live_broker_profiles WHERE profile_id = ?",
            (profile_id,),
        ).fetchone()
        if current is not None:
            same_binding = (
                current["broker"] == broker and current["account_id"] == account_id
                and current["server_name"] == server_name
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
                       SET broker = ?, account_id = ?, server_name = ?, connection_status = 'NOT_CONNECTED', live_execution_enabled = 0, updated_at = ?
                       WHERE profile_id = ?""",
                    (broker, account_id, server_name, now, profile_id),
                )
        else:
            db.execute(
                """INSERT INTO live_broker_profiles
                   (profile_id, broker, account_id, server_name, connection_status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 'NOT_CONNECTED', ?, ?)""",
                (profile_id, broker, account_id, server_name, now, now),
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


def set_profile_live_execution(profile_id: str, enabled: bool) -> dict:
    """Explicitly arm/disarm Live order delivery after verifying the paired real account."""
    if not isinstance(enabled, bool):
        raise ValueError("Live execution setting must be a boolean.")
    initialise_broker_profile_schema()
    binding = get_profile_broker(profile_id)
    if not binding.get("broker") or not binding.get("account_id") or not binding.get("server_name"):
        raise ValueError("A complete broker account and MT5 server binding is required.")
    if enabled:
        # Import lazily to avoid the accounts <-> bridge module dependency cycle.
        from app.live.bridge import get_bridge_status
        bridge = get_bridge_status(profile_id)
        if (
            bridge.get("connected") is not True
            or bridge.get("authenticated") is not True
            or bridge.get("trading_allowed") is not True
            or bridge.get("account_trade_mode") != "REAL"
            or bridge.get("broker") != binding["broker"]
            or str(bridge.get("account_id") or "") != str(binding["account_id"])
            or str(bridge.get("server") or "").casefold() != str(binding["server_name"]).casefold()
            or bridge.get("account_snapshot_usable") is not True
        ):
            raise ValueError("Live execution can only be armed against a fresh, authenticated, trading-enabled matching REAL MT5 account.")
    with get_connection() as db:
        changed = db.execute(
            "UPDATE live_broker_profiles SET live_execution_enabled=?, updated_at=? WHERE profile_id=?",
            (int(enabled), _now(), profile_id),
        ).rowcount
        if not changed:
            raise ValueError("Broker profile was not found.")
    return get_profile_broker(profile_id)

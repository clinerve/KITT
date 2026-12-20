"""Per-profile broker selection with a strict one-account binding.

This module stores provider/account identity only. It never stores passwords,
API secrets, investor passwords, or terminal credentials, and selection does
not imply that a broker session is connected.
"""

from __future__ import annotations

from datetime import datetime, timezone
import secrets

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
                terminal_id TEXT,
                account_trade_mode TEXT,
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
        if "terminal_id" not in columns:
            db.execute("ALTER TABLE live_broker_profiles ADD COLUMN terminal_id TEXT")
        if "account_trade_mode" not in columns:
            db.execute("ALTER TABLE live_broker_profiles ADD COLUMN account_trade_mode TEXT")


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


def get_profile_broker_binding(profile_id: str = DEFAULT_PROFILE_ID) -> dict:
    """Return the persisted account selection without inferring connection state."""
    initialise_broker_profile_schema()
    with get_connection() as db:
        row = db.execute(
            "SELECT profile_id, broker, account_id, server_name, terminal_id, account_trade_mode, connection_status, created_at, updated_at "
            "FROM live_broker_profiles WHERE profile_id = ?",
            (profile_id,),
        ).fetchone()
    if row is None:
        return {
            "profile_id": profile_id,
            "broker": None,
            "account_id": None,
            "connection_status": "NOT_CONFIGURED",
            "account_trade_mode": None,
            "connected": False,
            "order_submission_enabled": False,
            "adapter_status": "NOT_IMPLEMENTED",
        }
    result = dict(row)
    result["connected"] = False
    result["order_submission_enabled"] = False
    result["adapter_status"] = "NOT_IMPLEMENTED"
    return result


def get_profile_broker(profile_id: str = DEFAULT_PROFILE_ID) -> dict:
    """Return account selection enriched with the authoritative MT5 bridge state.

    The broker selector is not itself a broker adapter. Connection is established
    only by a fresh, authenticated heartbeat whose broker/account/server identity
    matches the persisted profile binding.
    """
    binding = get_profile_broker_binding(profile_id)
    if not binding.get("broker") or not binding.get("account_id"):
        return binding

    # Import lazily: bridge ingestion depends on the raw binding lookup above.
    from app.live.bridge import get_bridge_status, initialise_live_bridge_schema

    # The broker profile API is also used before the full application lifespan
    # in tests and maintenance commands. Ensure the authoritative heartbeat
    # store exists before reading it; schema initialisation is idempotent.
    initialise_live_bridge_schema()
    bridge = get_bridge_status(profile_id)
    bridge_status = str(bridge.get("status") or "NOT_PAIRED")
    connected = bridge.get("connected") is True and bridge.get("authenticated") is True
    if connected:
        connection_status = "CONNECTED"
    elif bridge_status == "PROFILE_BINDING_MISMATCH":
        connection_status = "ERROR"
    else:
        connection_status = "NOT_CONNECTED"

    binding.update({
        "connection_status": connection_status,
        "connected": connected,
        "authenticated": bridge.get("authenticated") is True,
        "bridge_status": bridge_status,
        "bridge_transport": "MT5",
        "heartbeat_age_seconds": bridge.get("heartbeat_age_seconds"),
        "account_snapshot_usable": bridge.get("account_snapshot_usable") is True,
        "account_trade_mode": bridge.get("account_trade_mode", "UNKNOWN"),
        "provider_adapter_status": "NOT_IMPLEMENTED",
        "adapter_status": "NOT_IMPLEMENTED",
        # Telemetry pairing must never implicitly arm execution.
        "order_submission_enabled": False,
    })
    return binding



def _quarantine_profile_execution_commands(db, profile_id: str, now: str) -> None:
    """Invalidate commands when a broker binding is removed or replaced.

    Queued commands never reached MT5 and can be expired. Delivered commands
    may already have reached the broker, so retain their terminal lease and
    require broker reconciliation rather than allowing a later account switch
    to make them executable again.
    """
    table = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mt5_execution_commands'"
    ).fetchone()
    if table is None:
        return
    db.execute("""
        UPDATE mt5_execution_commands
        SET state='EXPIRED', updated_at=?,
            result_json='{"reason":"Broker account binding changed","source":"BROKER_ACCOUNT_SWITCH"}'
        WHERE profile_id=? AND state='QUEUED'
    """, (now, profile_id))
    db.execute("""
        UPDATE mt5_execution_commands
        SET state='UNKNOWN', updated_at=?,
            result_json='{"reason":"Broker account binding changed after command delivery","source":"BROKER_ACCOUNT_SWITCH","reconciliation_required":true}'
        WHERE profile_id=? AND state='DELIVERED'
    """, (now, profile_id))
    optional_updates = (
        (
            "live_quick_execution_permissions",
            "UPDATE live_quick_execution_permissions SET armed=0,updated_at=? WHERE profile_id=?",
        ),
        (
            "live_long_execution_permissions",
            "UPDATE live_long_execution_permissions SET armed=0,updated_at=? WHERE profile_id=?",
        ),
        (
            "long_trading_runtime_state",
            "UPDATE long_trading_runtime_state SET enabled=0,updated_at=? WHERE profile_id=?",
        ),
    )
    for table_name, statement in optional_updates:
        exists = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,),
        ).fetchone()
        if exists is not None:
            db.execute(statement, (now, profile_id))

    quick_table = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='quick_trading_sessions'"
    ).fetchone()
    if quick_table is not None:
        prefix = f"broker:{profile_id}:"
        db.execute("""
            UPDATE quick_trading_sessions
            SET status='CLOSING', close_reason='BROKER_ACCOUNT_CHANGED',
                close_requested_at=COALESCE(close_requested_at,?), updated_at=?
            WHERE substr(account_id,1,?)=? AND execution_mode='BROKER_MONITOR_ONLY'
              AND status='RUNNING'
        """, (now, now, len(prefix), prefix))

def bind_profile_broker(
    profile_id: str,
    broker: str,
    account_id: str,
    replace_existing: bool = False,
    server_name: str | None = None,
    terminal_id: str | None = None,
    account_trade_mode: str | None = None,
) -> dict:
    profile_id = profile_id.strip()
    broker = broker.strip().upper()
    account_id = account_id.strip()
    server_name = str(server_name or "").strip() or None
    if server_name is not None and len(server_name) > 120:
        raise ValueError("Broker server name must be 120 characters or fewer.")
    terminal_id = str(terminal_id or "").strip() or None
    if terminal_id is not None and not 16 <= len(terminal_id) <= 128:
        raise ValueError("MT5 terminal ID must contain 16 to 128 characters.")
    account_trade_mode = str(account_trade_mode or "").strip().upper() or None
    if account_trade_mode is not None and account_trade_mode not in {"DEMO", "REAL", "CONTEST", "UNKNOWN"}:
        raise ValueError("MT5 account trade mode must be DEMO, REAL, CONTEST or UNKNOWN.")
    if account_trade_mode == "UNKNOWN":
        account_trade_mode = None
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
            "SELECT broker, account_id, server_name, terminal_id, account_trade_mode FROM live_broker_profiles WHERE profile_id = ?",
            (profile_id,),
        ).fetchone()
        if current is not None:
            same_account = (
                current["broker"] == broker and current["account_id"] == account_id
                and (
                    not str(current["server_name"] or "").strip()
                    or str(current["server_name"]).casefold() == str(server_name or "").casefold()
                )
            )
            current_terminal = str(current["terminal_id"] or "").strip()
            terminal_matches = terminal_id is None or not current_terminal or current_terminal == terminal_id
            current_mode = str(current["account_trade_mode"] or "").strip().upper()
            mode_matches = account_trade_mode is None or not current_mode or current_mode == account_trade_mode
            same_binding = same_account and terminal_matches and mode_matches
            if not same_binding and not replace_existing:
                raise ValueError(
                    "This profile already has one broker account bound. "
                    "Set replace_existing=true to explicitly replace it."
                )
            if same_binding:
                db.execute(
                    """UPDATE live_broker_profiles
                       SET server_name=CASE WHEN server_name IS NULL OR trim(server_name)=''
                                             THEN ? ELSE server_name END,
                           terminal_id=CASE WHEN terminal_id IS NULL OR trim(terminal_id)=''
                                            THEN ? ELSE terminal_id END,
                           account_trade_mode=CASE WHEN account_trade_mode IS NULL OR trim(account_trade_mode)=''
                                                   THEN ? ELSE account_trade_mode END,
                           updated_at=?
                       WHERE profile_id=?""",
                    (server_name, terminal_id, account_trade_mode, now, profile_id),
                )
            else:
                db.execute(
                    """UPDATE live_broker_profiles
                       SET broker = ?, account_id = ?, server_name = ?, terminal_id = ?,
                           account_trade_mode = ?, connection_status = 'NOT_CONNECTED', updated_at = ?
                       WHERE profile_id = ?""",
                    (broker, account_id, server_name, terminal_id, account_trade_mode, now, profile_id),
                )
                _quarantine_profile_execution_commands(db, profile_id, now)
        else:
            db.execute(
                """INSERT INTO live_broker_profiles
                   (profile_id, broker, account_id, server_name, terminal_id, account_trade_mode, connection_status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'NOT_CONNECTED', ?, ?)""",
                (profile_id, broker, account_id, server_name, terminal_id, account_trade_mode, now, now),
            )
    return get_profile_broker(profile_id)


def unbind_profile_broker(profile_id: str) -> dict:
    """Remove a broker binding only after a live, flat, execution-disabled snapshot.

    This is the controlled account-switch boundary. A missing or stale snapshot
    is never interpreted as a flat account, and outstanding terminal commands
    must be reconciled before the binding can be removed.
    """
    initialise_broker_profile_schema()
    binding = get_profile_broker_binding(profile_id)
    if not binding.get("broker"):
        return get_profile_broker(profile_id)

    if not str(binding.get("terminal_id") or "").strip():
        raise ValueError("Account switch blocked: authenticate the currently selected MT5 terminal and wait for automatic identity pairing before switching accounts.")

    from app.live.bridge import get_bridge_status
    bridge = get_bridge_status(profile_id)
    if bridge.get("connected") is not True or bridge.get("authenticated") is not True:
        raise ValueError("Account switch blocked: reconnect the currently paired MT5 terminal and wait for a fresh authenticated heartbeat.")
    if (
        bridge.get("broker") != binding.get("broker")
        or str(bridge.get("account_id") or "") != str(binding.get("account_id") or "")
        or str(bridge.get("server") or "").casefold() != str(binding.get("server_name") or "").casefold()
        or str(bridge.get("terminal_id") or "") != str(binding.get("terminal_id") or "")
    ):
        raise ValueError("Account switch blocked: the current terminal identity does not match the approved broker binding.")
    if bridge.get("account_snapshot_usable") is not True:
        raise ValueError("Account switch blocked: a complete current account snapshot is required.")
    if bridge.get("positions_snapshot_present") is not True:
        raise ValueError("Account switch blocked: MT5 has not supplied an explicit open-position snapshot.")
    if bridge.get("positions_truncated") is not False or not isinstance(bridge.get("positions"), list):
        raise ValueError("Account switch blocked: the open-position snapshot is incomplete; KITT will not assume the account is flat.")
    if bridge.get("positions"):
        raise ValueError("Account switch blocked: close or safely manage every open broker position before switching accounts.")
    if bridge.get("trading_allowed") is not False:
        raise ValueError("Account switch blocked: disable MT5 Algo Trading first, then wait for KITT to receive the updated terminal heartbeat.")

    from app.live.pairing import initialise_terminal_pairing_schema
    initialise_terminal_pairing_schema()
    now = _now()
    release_audit_id = secrets.token_hex(24)
    with get_connection() as db:
        # Expire stale rediscovery requests for the account being released,
        # but preserve a pending request for a newly logged-in MT5 account.
        db.execute(
            """UPDATE live_terminal_discoveries SET state='EXPIRED'
               WHERE profile_id=? AND state='PENDING' AND broker=? AND account_id=?
                 AND terminal_id=? AND lower(server_name)=lower(?)""",
            (profile_id, binding["broker"], str(binding["account_id"]),
             str(binding["terminal_id"]), str(binding["server_name"] or "")),
        )
        db.execute(
            """INSERT INTO live_terminal_pairing_audit
               (profile_id,request_id,event,broker,account_id,terminal_id,server_name,created_at)
               VALUES (?,?, 'ACCOUNT_RELEASED',?,?,?,?,?)""",
            (profile_id, release_audit_id, binding["broker"], str(binding["account_id"]),
             str(binding["terminal_id"]), str(binding["server_name"] or ""), now),
        )
        command_table = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mt5_execution_commands'"
        ).fetchone()
        if command_table is not None:
            unresolved = db.execute(
                """SELECT COUNT(*) AS total FROM mt5_execution_commands
                   WHERE profile_id=? AND state IN ('QUEUED','DELIVERED','ACCEPTED','UNKNOWN')""",
                (profile_id,),
            ).fetchone()["total"]
            if int(unresolved or 0):
                raise ValueError("Account switch blocked: outstanding or uncertain MT5 commands must be reconciled before changing accounts.")
        _quarantine_profile_execution_commands(db, profile_id, now)
        db.execute(
            "DELETE FROM live_broker_profiles WHERE profile_id = ?",
            (profile_id,),
        )
    return get_profile_broker(profile_id)


"""Persistent, isolated Long Trading broker ownership and authorization.

Long Trading deliberately has its own identity, risk controls and Live permission.
The module fails closed: it never infers ownership from the currently selected UI mode.
"""
from __future__ import annotations

import hashlib
import math
import sqlite3
from datetime import datetime, timezone
from typing import Any

from app.db.database import get_connection
from app.live.accounts import get_profile_broker
from app.live.bridge import get_bridge_status
from app.live.signal_delivery import _matching_terminal

MAX_MT5_MAGIC = 2_147_483_647
DEFAULT_RISK_PERCENT = 0.25
MAX_RISK_PERCENT = 0.50
DEFAULT_MAX_POSITIONS = 3
MAX_ALLOWED_POSITIONS = 10


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def initialise_long_trading_schema() -> None:
    with get_connection() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS long_trading_account_ownership (
            profile_id TEXT NOT NULL,
            broker TEXT NOT NULL CHECK (broker IN ('EXNESS','HEADWAY')),
            broker_account_id TEXT NOT NULL,
            server_name TEXT NOT NULL,
            magic_number INTEGER NOT NULL CHECK (magic_number BETWEEN 1 AND 2147483647),
            comment_tag TEXT NOT NULL CHECK (comment_tag LIKE 'KL%'),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY(profile_id, broker, broker_account_id, server_name),
            UNIQUE(profile_id, broker, broker_account_id, magic_number),
            UNIQUE(profile_id, broker, broker_account_id, comment_tag)
        );
        CREATE TABLE IF NOT EXISTS long_trading_risk_limits (
            profile_id TEXT NOT NULL,
            broker TEXT NOT NULL,
            broker_account_id TEXT NOT NULL,
            server_name TEXT NOT NULL,
            risk_percent REAL NOT NULL DEFAULT 0.25 CHECK(risk_percent >= 0.01 AND risk_percent <= 0.50),
            max_positions INTEGER NOT NULL DEFAULT 3 CHECK(max_positions BETWEEN 1 AND 10),
            max_total_risk_percent REAL NOT NULL DEFAULT 1.00 CHECK(max_total_risk_percent >= 0.01 AND max_total_risk_percent <= 2.00),
            updated_at TEXT NOT NULL,
            PRIMARY KEY(profile_id, broker, broker_account_id, server_name)
        );
        CREATE TABLE IF NOT EXISTS live_long_execution_permissions (
            profile_id TEXT PRIMARY KEY,
            broker TEXT NOT NULL,
            account_id TEXT NOT NULL,
            server_name TEXT NOT NULL,
            armed INTEGER NOT NULL DEFAULT 0 CHECK(armed IN (0,1)),
            risk_percent REAL NOT NULL DEFAULT 0.25 CHECK(risk_percent >= 0.01 AND risk_percent <= 0.25),
            armed_at TEXT,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS long_trading_runtime_state (
            profile_id TEXT PRIMARY KEY,
            broker TEXT NOT NULL,
            broker_account_id TEXT NOT NULL,
            server_name TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
            enabled_at TEXT,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS long_trading_position_ledger (
            profile_id TEXT NOT NULL,
            broker TEXT NOT NULL,
            broker_account_id TEXT NOT NULL,
            server_name TEXT NOT NULL,
            position_ticket TEXT NOT NULL,
            symbol TEXT NOT NULL CHECK(symbol IN ('EURUSD','XAUUSD')),
            direction TEXT NOT NULL CHECK(direction IN ('BUY','SELL')),
            volume REAL NOT NULL CHECK(volume > 0),
            original_volume REAL NOT NULL DEFAULT 0 CHECK(original_volume >= 0),
            entry_price REAL NOT NULL CHECK(entry_price > 0),
            status TEXT NOT NULL CHECK(status IN ('OPEN','CLOSED')),
            gross_pnl REAL NOT NULL DEFAULT 0,
            commission REAL NOT NULL DEFAULT 0,
            swap REAL NOT NULL DEFAULT 0,
            fees REAL NOT NULL DEFAULT 0,
            net_pnl REAL NOT NULL DEFAULT 0,
            opened_at TEXT NOT NULL,
            closed_at TEXT,
            last_reconciled_at TEXT NOT NULL,
            PRIMARY KEY(profile_id, broker, broker_account_id, server_name, position_ticket)
        );
        CREATE INDEX IF NOT EXISTS idx_long_ledger_status
        ON long_trading_position_ledger(profile_id, broker_account_id, status);
        """)
        # Existing rows cannot safely reconstruct original size from a partial
        # remaining volume. Keep 0 as explicitly unknown; never fabricate it.
        columns = {row["name"] for row in db.execute(
            "PRAGMA table_info(long_trading_position_ledger)"
        ).fetchall()}
        if "original_volume" not in columns:
            db.execute(
                "ALTER TABLE long_trading_position_ledger "
                "ADD COLUMN original_volume REAL NOT NULL DEFAULT 0"
            )


def _same_identity(left: dict[str, Any], right: dict[str, Any]) -> bool:
    """Compare account identity while treating MT5 server names case-insensitively."""
    return (
        str(left.get("profile_id") or "") == str(right.get("profile_id") or "")
        and str(left.get("broker") or "").upper() == str(right.get("broker") or "").upper()
        and str(left.get("broker_account_id") or "") == str(right.get("broker_account_id") or "")
        and str(left.get("server_name") or "").casefold() == str(right.get("server_name") or "").casefold()
    )


def _identity(profile_id: str, binding: dict[str, Any], bridge: dict[str, Any]) -> dict[str, str]:
    if not profile_id or not isinstance(binding, dict) or not isinstance(bridge, dict):
        raise ValueError("A broker profile and authenticated bridge identity are required.")
    broker = str(binding.get("broker") or "").upper()
    account_id = str(binding.get("account_id") or "")
    server = str(binding.get("server_name") or "")
    if broker not in {"EXNESS", "HEADWAY"} or not account_id or not server:
        raise ValueError("A complete broker, account ID and server binding is required.")
    if bridge.get("connected") is not True or bridge.get("authenticated") is not True:
        raise ValueError("A fresh authenticated MT5 bridge is required.")
    if (bridge.get("profile_id") != profile_id or bridge.get("broker") != broker
        or str(bridge.get("account_id") or "") != account_id
        or str(bridge.get("server") or "").casefold() != server.casefold()):
        raise ValueError("MT5 bridge identity does not match the selected Long Trading account.")
    return {"profile_id": profile_id, "broker": broker, "broker_account_id": account_id,
            "server_name": server}


def bind_long_trading_account(profile_id: str) -> dict[str, Any]:
    """Create/retrieve an immutable Long identity for the currently selected broker account."""
    initialise_long_trading_schema()
    binding = get_profile_broker(profile_id)
    bridge = get_bridge_status(profile_id)
    identity = _identity(profile_id, binding, bridge)
    digest = hashlib.sha256(("KITT-LONG:" + ":".join(identity.values())).encode()).hexdigest()
    magic = int(digest[:8], 16) % MAX_MT5_MAGIC + 1
    tag = "KL" + digest[:10].upper()
    now = _now()
    with get_connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""SELECT * FROM long_trading_account_ownership
            WHERE profile_id=? AND broker=? AND broker_account_id=? AND lower(server_name)=lower(?)""",
            tuple(identity.values())).fetchone()
        if row is None:
            try:
                db.execute("""INSERT INTO long_trading_account_ownership
                    (profile_id,broker,broker_account_id,server_name,magic_number,comment_tag,created_at,updated_at)
                    VALUES (?,?,?,?,?,?,?,?)""",
                    (*identity.values(), magic, tag, now, now))
            except sqlite3.IntegrityError as error:
                raise ValueError("Long Trading ownership identity conflicts with an existing binding.") from error
            row = db.execute("""SELECT * FROM long_trading_account_ownership
                WHERE profile_id=? AND broker=? AND broker_account_id=? AND lower(server_name)=lower(?)""",
                tuple(identity.values())).fetchone()
        db.execute("""INSERT OR IGNORE INTO long_trading_risk_limits
            (profile_id,broker,broker_account_id,server_name,updated_at) VALUES (?,?,?,?,?)""",
            (*identity.values(), now))
        return dict(row)


def read_long_trading_risk_limits(profile_id: str) -> dict[str, Any]:
    initialise_long_trading_schema()
    ownership = get_long_trading_ownership(profile_id)
    if ownership is None:
        raise ValueError("Long Trading must be bound to an MT5 account before risk limits can be read.")
    with get_connection() as db:
        row = db.execute("""SELECT * FROM long_trading_risk_limits
            WHERE profile_id=? AND broker=? AND broker_account_id=? AND lower(server_name)=lower(?)""",
            (profile_id, ownership["broker"], ownership["broker_account_id"], ownership["server_name"])).fetchone()
    return dict(row)


def get_long_trading_ownership(profile_id: str) -> dict[str, Any] | None:
    initialise_long_trading_schema()
    binding = get_profile_broker(profile_id)
    if not binding:
        return None
    with get_connection() as db:
        row = db.execute("""SELECT * FROM long_trading_account_ownership
            WHERE profile_id=? AND broker=? AND broker_account_id=? AND lower(server_name)=lower(?)""",
            (profile_id, binding.get("broker"), str(binding.get("account_id") or ""),
             str(binding.get("server_name") or ""))).fetchone()
    return dict(row) if row else None


def set_long_trading_risk_limits(profile_id: str, *, risk_percent: float,
                                 max_positions: int, max_total_risk_percent: float = 1.0) -> dict[str, Any]:
    ownership = get_long_trading_ownership(profile_id)
    if ownership is None:
        raise ValueError("Bind Long Trading ownership before configuring its risk limits.")
    values = (risk_percent, max_total_risk_percent)
    if any(isinstance(v, bool) or not math.isfinite(float(v)) for v in values):
        raise ValueError("Risk limits must be finite numbers.")
    if not 0.01 <= float(risk_percent) <= MAX_RISK_PERCENT:
        raise ValueError("Long per-position risk must be between 0.01% and 0.50%.")
    if not isinstance(max_positions, int) or isinstance(max_positions, bool) or not 1 <= max_positions <= MAX_ALLOWED_POSITIONS:
        raise ValueError("Long maximum positions must be between 1 and 10.")
    if not float(risk_percent) <= float(max_total_risk_percent) <= 2.0:
        raise ValueError("Long total risk must be at least per-position risk and no more than 2.00%.")
    now = _now()
    with get_connection() as db:
        db.execute("""UPDATE long_trading_risk_limits SET risk_percent=?,max_positions=?,
            max_total_risk_percent=?,updated_at=? WHERE profile_id=? AND broker=?
            AND broker_account_id=? AND lower(server_name)=lower(?)""",
            (float(risk_percent), max_positions, float(max_total_risk_percent), now,
             profile_id, ownership["broker"], ownership["broker_account_id"], ownership["server_name"]))
    return read_long_trading_risk_limits(profile_id)


def _ensure_long_research_schedules() -> list[dict[str, Any]]:
    """Create conservative defaults only on a brand-new scheduler; respect configured schedules."""
    from app.services.research_scheduler import configure_schedule, get_schedules
    schedules = get_schedules()
    if not schedules:
        for symbol in ("XAUUSD", "EURUSD"):
            configure_schedule(symbol, "M15", True, 15)
            configure_schedule(symbol, "H1", True, 60)
        schedules = get_schedules()
    if not any(item.get("enabled") for item in schedules):
        raise ValueError("Enable at least one research schedule before activating unattended Long Trading.")
    return schedules


def set_long_trading_activation(profile_id: str, *, enabled: bool) -> dict[str, Any]:
    """Persist Long runtime activation against the exact currently selected broker account."""
    initialise_long_trading_schema()
    if not isinstance(enabled, bool):
        raise ValueError("Long activation must be a boolean.")
    if not enabled:
        now = _now()
        with get_connection() as db:
            db.execute("UPDATE long_trading_runtime_state SET enabled=0,updated_at=? WHERE profile_id=?",
                       (now, profile_id))
            table = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mt5_execution_commands'").fetchone()
            if table:
                db.execute("""UPDATE mt5_execution_commands SET state='EXPIRED',updated_at=?,
                    result_json='{"reason":"Long runtime disabled before broker delivery"}'
                    WHERE profile_id=? AND owner_strategy='LONG' AND command_type='OPEN'
                    AND state='QUEUED'""", (now, profile_id))
                db.execute("""UPDATE mt5_execution_commands SET state='UNKNOWN',updated_at=?,
                    result_json='{"reason":"Long runtime disabled after broker delivery","reconciliation_required":true}'
                    WHERE profile_id=? AND owner_strategy='LONG' AND command_type='OPEN'
                    AND state='DELIVERED'""", (now, profile_id))
        return read_long_trading_activation(profile_id)
    binding = get_profile_broker(profile_id)
    bridge = get_bridge_status(profile_id)
    identity = _identity(profile_id, binding, bridge)
    ownership = get_long_trading_ownership(profile_id)
    if ownership is None or not _same_identity(ownership, identity):
        raise ValueError("Bind persistent Long Trading account ownership before activation.")
    if bridge.get("account_snapshot_usable") is not True or bridge.get("trading_allowed") is not True:
        raise ValueError("Long activation requires a usable broker account snapshot and trading permission.")
    mode = str(bridge.get("account_trade_mode") or "").upper()
    if mode == "REAL":
        permission = read_live_long_execution_permission(profile_id)
        if permission.get("armed") is not True:
            raise ValueError("REAL Long activation requires its own explicitly armed account-bound permission.")
    elif mode == "DEMO":
        if bridge.get("demo_entry_armed") is not True:
            raise ValueError("Long activation requires the authenticated MT5 EA Demo entry switch to be armed.")
    else:
        raise ValueError("Long activation requires a verified DEMO or REAL MT5 account.")
    _ensure_long_research_schedules()
    now = _now()
    with get_connection() as db:
        db.execute("""INSERT INTO long_trading_runtime_state
            (profile_id,broker,broker_account_id,server_name,enabled,enabled_at,updated_at)
            VALUES (?,?,?,?,1,?,?) ON CONFLICT(profile_id) DO UPDATE SET
            broker=excluded.broker,broker_account_id=excluded.broker_account_id,
            server_name=excluded.server_name,enabled=1,enabled_at=excluded.enabled_at,
            updated_at=excluded.updated_at""",
            (profile_id, identity["broker"], identity["broker_account_id"],
             identity["server_name"], now, now))
    return read_long_trading_activation(profile_id)


def read_long_trading_activation(profile_id: str) -> dict[str, Any]:
    initialise_long_trading_schema()
    with get_connection() as db:
        row = db.execute("SELECT * FROM long_trading_runtime_state WHERE profile_id=?",
                         (profile_id,)).fetchone()
    if row is None:
        return {"profile_id": profile_id, "enabled": False, "reason": "Long Trading has not been activated."}
    binding = get_profile_broker(profile_id)
    bridge = get_bridge_status(profile_id)
    identity_matches = bool(binding and row["broker"] == binding.get("broker")
        and str(row["broker_account_id"]) == str(binding.get("account_id") or "")
        and str(row["server_name"]).casefold() == str(binding.get("server_name") or "").casefold())
    if identity_matches:
        try:
            _identity(profile_id, binding, bridge)
        except ValueError:
            identity_matches = False
    mode = str(bridge.get("account_trade_mode") or "").upper()
    if mode == "DEMO":
        entry_permission_ready = bridge.get("demo_entry_armed") is True
    elif mode == "REAL":
        entry_permission_ready = read_live_long_execution_permission(profile_id).get("armed") is True
    else:
        entry_permission_ready = False
    active = bool(row["enabled"] and identity_matches
        and bridge.get("account_snapshot_usable") is True
        and bridge.get("trading_allowed") is True
        and entry_permission_ready)
    reason = None
    if row["enabled"] and not identity_matches:
        reason = "Broker account or authenticated MT5 terminal changed; Long runtime is paused."
    elif row["enabled"] and mode == "REAL" and not entry_permission_ready:
        reason = "REAL Long permission is not armed for this exact MT5 account; new entries are paused."
    elif row["enabled"] and mode == "DEMO" and not entry_permission_ready:
        reason = "The authenticated MT5 EA Demo entry switch is disarmed; new Long entries are paused."
    elif row["enabled"] and mode not in {"DEMO", "REAL"}:
        reason = "Long runtime requires a verified DEMO or REAL MT5 account."
    return {**dict(row), "enabled": active, "configured_enabled": bool(row["enabled"]),
            "account_mode": mode or None, "reason": reason}


def _verified_real_terminal(binding: dict[str, Any], bridge: dict[str, Any]) -> bool:
    server = str(bridge.get("server") or "").strip().casefold()
    return (
        _matching_terminal(binding, bridge)
        and bridge.get("account_trade_mode") == "REAL"
        and bool(server)
        and "demo" not in server
        and "trial" not in server
        and bridge.get("account_snapshot_usable") is True
        and bridge.get("trading_allowed") is True
    )


def read_live_long_execution_permission(profile_id: str) -> dict[str, Any]:
    initialise_long_trading_schema()
    binding = get_profile_broker(profile_id)
    bridge = get_bridge_status(profile_id)
    with get_connection() as db:
        row = db.execute("SELECT * FROM live_long_execution_permissions WHERE profile_id=?",
                         (profile_id,)).fetchone()
    identity_ok = bool(binding and row and row["broker"] == binding.get("broker")
        and str(row["account_id"]) == str(binding.get("account_id") or "")
        and str(row["server_name"]).casefold() == str(binding.get("server_name") or "").casefold())
    terminal_ready = bool(binding and _verified_real_terminal(binding, bridge))
    ea_capable = bridge.get("live_long_entry_capable") is True
    configured_armed = bool(row and row["armed"] and identity_ok)
    if row and row["armed"] and (not identity_ok or not terminal_ready):
        with get_connection() as db:
            db.execute("UPDATE live_long_execution_permissions SET armed=0,updated_at=? WHERE profile_id=?",
                       (_now(), profile_id))
        configured_armed = False
    return {"profile_id": profile_id,
            "armed": bool(configured_armed and terminal_ready and ea_capable),
            "configured_armed": configured_armed,
            "terminal_ready": terminal_ready,
            "ea_capable": ea_capable,
            "risk_percent": float(row["risk_percent"]) if row else DEFAULT_RISK_PERCENT,
            "account_mode": bridge.get("account_trade_mode", "UNKNOWN")}


def arm_live_long_execution(profile_id: str, *, armed: bool, risk_percent: float = 0.25) -> dict[str, Any]:
    initialise_long_trading_schema()
    if not isinstance(armed, bool):
        raise ValueError("Long Live permission must be a boolean.")
    if not armed:
        with get_connection() as db:
            db.execute("UPDATE live_long_execution_permissions SET armed=0,updated_at=? WHERE profile_id=?",
                       (_now(), profile_id))
            table = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mt5_execution_commands'").fetchone()
            if table:
                db.execute("""UPDATE mt5_execution_commands SET state='EXPIRED',updated_at=?,
                    result_json='{"reason":"Long REAL permission is disarmed"}'
                    WHERE profile_id=? AND long_account_id IS NOT NULL AND owner_strategy='LONG'
                    AND command_type='OPEN' AND state='QUEUED'""", (_now(), profile_id))
                db.execute("""UPDATE mt5_execution_commands SET state='UNKNOWN',updated_at=?,
                    result_json='{"reason":"Long REAL permission is disarmed","reconciliation_required":true}'
                    WHERE profile_id=? AND long_account_id IS NOT NULL AND owner_strategy='LONG'
                    AND command_type='OPEN' AND state='DELIVERED'""", (_now(), profile_id))
        return read_live_long_execution_permission(profile_id)
    if isinstance(risk_percent, bool) or not math.isfinite(float(risk_percent)) or not 0.01 <= float(risk_percent) <= 0.25:
        raise ValueError("Live Long risk must be between 0.01% and 0.25% per position.")
    binding = get_profile_broker(profile_id)
    bridge = get_bridge_status(profile_id)
    if not _verified_real_terminal(binding, bridge) or bridge.get("live_long_entry_capable") is not True:
        raise ValueError("Live Long permission requires a fresh authenticated REAL MT5 account and its EA REAL Long switch.")
    now = _now()
    with get_connection() as db:
        db.execute("""
            INSERT INTO live_long_execution_permissions
                (profile_id,broker,account_id,server_name,armed,risk_percent,armed_at,updated_at)
            VALUES (?,?,?,?,1,?,?,?)
            ON CONFLICT(profile_id) DO UPDATE SET
                broker=excluded.broker, account_id=excluded.account_id,
                server_name=excluded.server_name, armed=1,
                risk_percent=excluded.risk_percent, armed_at=excluded.armed_at,
                updated_at=excluded.updated_at
        """, (profile_id, binding["broker"], str(binding["account_id"]),
              str(binding["server_name"]), float(risk_percent), now, now))
    return {"profile_id": profile_id, "broker": binding["broker"],
            "account_id": str(binding["account_id"]), "server_name": binding["server_name"],
            "armed": True, "configured_armed": True, "terminal_ready": True,
            "account_mode": "REAL", "risk_percent": float(risk_percent), "armed_at": now}


def identify_long_positions(profile_id: str, bridge_snapshot: dict[str, Any]) -> dict[str, Any]:
    ownership = get_long_trading_ownership(profile_id)
    if ownership is None:
        raise ValueError("Long Trading has no persisted MT5 ownership binding.")
    identity = _identity(profile_id, get_profile_broker(profile_id), bridge_snapshot)
    if not _same_identity(identity, ownership):
        raise ValueError("Bridge identity does not match Long Trading ownership.")
    positions = bridge_snapshot.get("positions")
    if not isinstance(positions, list):
        raise ValueError("Broker position snapshot is malformed.")
    owned, ambiguous = [], 0
    seen_tickets: set[str] = set()
    seen_owned_position_ids: set[str] = set()
    for p in positions:
        if not isinstance(p, dict):
            raise ValueError("Broker position snapshot contains malformed data.")
        ticket = str(p.get("ticket") or "")
        if not ticket or ticket in seen_tickets:
            raise ValueError("Broker position snapshot contains missing or duplicate tickets.")
        seen_tickets.add(ticket)
        magic_match = p.get("magic") == ownership["magic_number"]
        comment = str(p.get("comment") or "")
        comment_match = comment == ownership["comment_tag"] or comment.startswith(ownership["comment_tag"] + ":")
        if magic_match and comment_match:
            # MT5's position ticket can change while POSITION_IDENTIFIER remains
            # stable. Never fall back to the mutable ticket: doing so can create
            # duplicate ledger rows after a ticket migration or reconnect.
            position_id = str(p.get("position_id") or "")
            if not position_id:
                raise ValueError("Owned broker position is missing its stable position identifier.")
            if position_id in seen_owned_position_ids:
                raise ValueError("Broker position snapshot contains duplicate stable position identifiers.")
            seen_owned_position_ids.add(position_id)
            owned.append(p)
        elif magic_match or comment_match:
            ambiguous += 1
    if ambiguous:
        raise ValueError("A broker position partially matches Long ownership; reconciliation is blocked.")
    return {"ownership": ownership, "owned_positions": owned,
            "owned_position_count": len(owned), "ownership_verified": True}


def reconcile_long_position_ledger(profile_id: str, bridge_snapshot: dict[str, Any],
                                   deals: list[dict[str, Any]], *,
                                   positions_complete: bool = False,
                                   deals_complete: bool = False) -> dict[str, Any]:
    """Persist broker-confirmed positions only with explicit complete-history evidence.

    positions_complete protects absence-based closure decisions; deals_complete
    independently proves that the supplied deal list is a complete history window.
    It defaults closed so partial pages cannot become final broker accounting.
    """
    if deals_complete is not True:
        raise ValueError("Long ledger reconciliation requires explicitly complete broker deal history.")
    if not isinstance(deals, list):
        raise ValueError("A complete broker deal-history list is required.")
    if not isinstance(positions_complete, bool):
        raise ValueError("Position snapshot completeness must be a boolean.")
    matched = identify_long_positions(profile_id, bridge_snapshot)
    ownership = matched["ownership"]
    now = _now()
    open_tickets = {str(p["position_id"]) for p in matched["owned_positions"]}
    # Deals must carry both ownership tags; never attribute account-wide P/L by symbol alone.
    totals: dict[str, dict[str, float]] = {}
    seen_deal_tickets: set[str] = set()
    for d in deals:
        if not isinstance(d, dict):
            raise ValueError("Broker deal history contains malformed data.")
        magic_ok = d.get("magic") == ownership["magic_number"]
        comment = str(d.get("comment") or "")
        comment_ok = comment == ownership["comment_tag"] or comment.startswith(ownership["comment_tag"] + ":")
        if magic_ok != comment_ok:
            raise ValueError("Broker deal has ambiguous Long ownership tags.")
        if not (magic_ok and comment_ok):
            continue
        deal_ticket = str(d.get("ticket") or "")
        if not deal_ticket or deal_ticket in seen_deal_tickets:
            raise ValueError("Owned broker deal history contains a missing or duplicate deal ticket.")
        seen_deal_tickets.add(deal_ticket)
        ticket = str(d.get("position_id") or d.get("position_ticket") or "")
        if not ticket:
            raise ValueError("Owned broker deal is missing its position identifier.")
        entry = str(d.get("entry") or "").upper()
        if entry not in {"IN", "OUT", "OUT_BY", "INOUT"}:
            raise ValueError("Owned broker deal has an unsupported entry classification.")
        direction = str(d.get("direction") or "").upper()
        if direction not in {"BUY", "SELL"}:
            raise ValueError("Owned broker deal has an unsupported direction.")
        try:
            deal_volume = float(d.get("volume"))
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError("Owned broker deal has an invalid volume.") from error
        if not math.isfinite(deal_volume) or deal_volume <= 0:
            raise ValueError("Owned broker deal volume must be finite and positive.")
        bucket = totals.setdefault(ticket, {
            "gross": 0.0, "commission": 0.0, "swap": 0.0, "fees": 0.0,
            "entry_volume": 0.0, "exit_volume": 0.0, "has_inout": False,
            "signed_volume": 0.0,
        })
        bucket["signed_volume"] += deal_volume if direction == "BUY" else -deal_volume
        if entry == "IN":
            bucket["entry_volume"] += deal_volume
        elif entry in {"OUT", "OUT_BY"}:
            bucket["exit_volume"] += deal_volume
        elif entry == "INOUT":
            # A netting reversal closes the old exposure and opens residual
            # exposure in the opposite direction under the same position ID.
            # Directional signed volume below tracks the residual net exposure.
            bucket["has_inout"] = True
            bucket["exit_volume"] += deal_volume
        for key, field in (("gross","profit"),("commission","commission"),("swap","swap"),("fees","fee")):
            try:
                value = float(d.get(field) or 0.0)
            except (TypeError, ValueError, OverflowError) as error:
                raise ValueError("Broker deal contains an invalid P/L or cost value.") from error
            if not math.isfinite(value):
                raise ValueError("Broker deal contains a non-finite P/L or cost value.")
            bucket[key] += value
    with get_connection() as db:
        for p in matched["owned_positions"]:
            ticket = str(p.get("position_id") or p["ticket"])
            symbol = str(p.get("symbol") or "")
            direction = str(p.get("type") or p.get("direction") or "").upper()
            direction = "BUY" if direction in {"BUY","0"} else "SELL" if direction in {"SELL","1"} else ""
            try:
                volume = float(p.get("volume") or 0)
                price = float(p.get("price_open") or p.get("open_price") or 0)
                floating_profit = float(p.get("profit") or 0)
                floating_swap = float(p.get("swap") or 0)
            except (TypeError, ValueError, OverflowError) as error:
                raise ValueError("Owned open position contains invalid numeric fields.") from error
            if (symbol not in {"EURUSD","XAUUSD"} or direction not in {"BUY","SELL"}
                or not all(math.isfinite(value) for value in (volume, price, floating_profit, floating_swap))
                or volume <= 0 or price <= 0):
                raise ValueError("Owned open position is missing valid instrument, direction, volume, entry price or finite P/L.")
            costs = totals.get(ticket, {})
            prior = db.execute("""SELECT original_volume FROM long_trading_position_ledger
                WHERE profile_id=? AND broker=? AND broker_account_id=?
                AND lower(server_name)=lower(?) AND position_ticket=?""",
                (profile_id, ownership["broker"], ownership["broker_account_id"],
                 ownership["server_name"], ticket)).fetchone()
            original_volume = float(costs.get("entry_volume", 0.0) or 0.0)
            if original_volume <= 0 and prior is not None:
                original_volume = float(prior["original_volume"] or 0.0)
            gross = float(costs.get("gross", 0)) + floating_profit
            commission = float(costs.get("commission", 0))
            # Realised swap from partial exits and current floating swap are
            # distinct amounts; both belong in the position's net P/L.
            swap = float(costs.get("swap", 0)) + floating_swap
            fees = float(costs.get("fees", 0))
            db.execute("""INSERT INTO long_trading_position_ledger
                (profile_id,broker,broker_account_id,server_name,position_ticket,symbol,direction,volume,
                 original_volume,entry_price,status,gross_pnl,commission,swap,fees,net_pnl,opened_at,last_reconciled_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,'OPEN',?,?,?,?,?,?,?)
                ON CONFLICT(profile_id,broker,broker_account_id,server_name,position_ticket) DO UPDATE SET
                direction=excluded.direction,volume=excluded.volume,
                original_volume=CASE WHEN long_trading_position_ledger.original_volume<=0
                    THEN excluded.original_volume ELSE long_trading_position_ledger.original_volume END,
                entry_price=excluded.entry_price,gross_pnl=excluded.gross_pnl,commission=excluded.commission,swap=excluded.swap,
                fees=excluded.fees,net_pnl=excluded.net_pnl,last_reconciled_at=excluded.last_reconciled_at""",
                (profile_id,ownership["broker"],ownership["broker_account_id"],ownership["server_name"],
                 ticket,symbol,direction,volume,original_volume,price,gross,commission,swap,fees,gross+commission+swap+fees,
                 str(p.get("time") or now),now))
        # An absent ticket is evidence of closure only when MT5 confirms the
        # position snapshot was not truncated. Otherwise it may simply be omitted.
        open_ledger_rows = db.execute("""SELECT position_ticket
            FROM long_trading_position_ledger
            WHERE profile_id=? AND broker=? AND broker_account_id=?
            AND lower(server_name)=lower(?) AND status='OPEN'""",
            (profile_id, ownership["broker"], ownership["broker_account_id"],
             ownership["server_name"])).fetchall()
        existing_open_tickets = {str(row["position_ticket"]) for row in open_ledger_rows}
        # Every previously-open ledger position absent from a complete broker
        # snapshot needs positive closure evidence. It may have aged out of the
        # retained history window; absence alone is never proof of a close.
        closed_tickets = sorted(existing_open_tickets - open_tickets) if positions_complete else []
        held_partial_closures = 0
        held_missing_closure_evidence = 0
        for ticket in closed_tickets:
            # Compare cumulative exits with the original cumulative entry volume,
            # not the ledger's latest remaining volume. Comparing against remaining
            # volume misclassifies a second partial exit as a full close because the
            # history contains every earlier OUT deal as well.
            values = totals.get(ticket, {})
            entry_volume = float(values.get("entry_volume", 0.0))
            exit_volume = float(values.get("exit_volume", 0.0))
            signed_volume = float(values.get("signed_volume", 0.0))
            if entry_volume <= 0 or exit_volume <= 0:
                held_missing_closure_evidence += 1
                continue
            tolerance = max(1e-8, entry_volume * 1e-6)
            # MT5 deal direction is the transaction side. Summing signed deal
            # volume reconstructs residual net exposure, including INOUT
            # reversals: the reversal deal closes the old side and opens only
            # its excess volume on the opposite side.
            if (exit_volume + tolerance < entry_volume
                    or abs(signed_volume) > tolerance):
                held_partial_closures += 1
                continue
            gross = float(values["gross"])
            commission = float(values["commission"])
            swap = float(values["swap"])
            fees = float(values["fees"])
            db.execute("""UPDATE long_trading_position_ledger SET status='CLOSED',closed_at=?,
                original_volume=CASE WHEN original_volume<=0 THEN ? ELSE original_volume END,
                gross_pnl=?,commission=?,swap=?,fees=?,net_pnl=?,last_reconciled_at=?
                WHERE profile_id=? AND broker=? AND broker_account_id=? AND lower(server_name)=lower(?)
                AND position_ticket=? AND status='OPEN'""",
                (now,entry_volume,gross,commission,swap,fees,gross+commission+swap+fees,now,
                 profile_id,ownership["broker"],ownership["broker_account_id"],ownership["server_name"],ticket))
        # Broker history can be corrected or enriched after a position was first
        # closed. Reconcile the P/L of already-closed rows whenever the currently
        # supplied history still proves zero residual exposure; never silently
        # overwrite a closed result from incomplete or contradictory evidence.
        held_closed_late_updates = 0
        reconciled_closed_late_updates = 0
        if positions_complete:
            for ticket, values in totals.items():
                if ticket in open_tickets:
                    continue
                prior_closed = db.execute("""SELECT 1 FROM long_trading_position_ledger
                    WHERE profile_id=? AND broker=? AND broker_account_id=?
                    AND lower(server_name)=lower(?) AND position_ticket=? AND status='CLOSED'""",
                    (profile_id, ownership["broker"], ownership["broker_account_id"],
                     ownership["server_name"], ticket)).fetchone()
                if prior_closed is None:
                    continue
                entry_volume = float(values.get("entry_volume", 0.0))
                exit_volume = float(values.get("exit_volume", 0.0))
                signed_volume = float(values.get("signed_volume", 0.0))
                tolerance = max(1e-8, entry_volume * 1e-6)
                if (entry_volume <= 0 or exit_volume + tolerance < entry_volume
                        or abs(signed_volume) > tolerance):
                    held_closed_late_updates += 1
                    continue
                gross = float(values["gross"])
                commission = float(values["commission"])
                swap = float(values["swap"])
                fees = float(values["fees"])
                db.execute("""UPDATE long_trading_position_ledger SET
                    gross_pnl=?,commission=?,swap=?,fees=?,net_pnl=?,last_reconciled_at=?
                    WHERE profile_id=? AND broker=? AND broker_account_id=?
                    AND lower(server_name)=lower(?) AND position_ticket=? AND status='CLOSED'""",
                    (gross, commission, swap, fees, gross+commission+swap+fees, now,
                     profile_id, ownership["broker"], ownership["broker_account_id"],
                     ownership["server_name"], ticket))
                reconciled_closed_late_updates += 1
        rows = db.execute("""SELECT status,COUNT(*) AS count,COALESCE(SUM(net_pnl),0) AS net_pnl
            FROM long_trading_position_ledger WHERE profile_id=? AND broker=? AND broker_account_id=?
            AND lower(server_name)=lower(?) GROUP BY status""",
            (profile_id,ownership["broker"],ownership["broker_account_id"],ownership["server_name"])).fetchall()
    closure_status = (
        "held_open_incomplete_position_snapshot" if not positions_complete else
        "held_open_missing_closure_evidence" if held_missing_closure_evidence else
        "held_open_netting_reversal_requires_review"
        if any(values.get("has_inout") for values in totals.values()) and held_partial_closures else
        "held_open_insufficient_exit_volume" if held_partial_closures else
        "held_closed_late_deal_evidence_requires_review" if held_closed_late_updates else "complete"
    )
    learning_result = None
    if closure_status == "complete":
        # Only fully reconciled broker outcomes enter their own account-scoped,
        # versioned learning store. They never enter virtual DEMO statistics.
        from app.services.long_trading_learning import record_verified_long_outcomes
        learning_result = record_verified_long_outcomes(
            profile_id, ownership["broker"], ownership["broker_account_id"],
            ownership["server_name"], str(bridge_snapshot.get("account_trade_mode") or ""),
            connection_factory=get_connection,
        )
    return {"ownership_verified": True, "open_position_count": len(open_tickets),
            "positions_complete": positions_complete,
            "held_partial_closure_count": held_partial_closures,
            "held_missing_closure_evidence_count": held_missing_closure_evidence,
            "held_closed_late_update_count": held_closed_late_updates,
            "reconciled_closed_late_update_count": reconciled_closed_late_updates,
            "closure_accounting_status": closure_status,
            "long_learning": learning_result,
            "position_ledger": [dict(r) for r in rows]}

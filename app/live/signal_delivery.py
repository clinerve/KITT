"""Account-scoped, read-only signal delivery for the MQL5 connector.

Signals are published only by an internal caller that supplies an explicit
risk approval reference. Polling and acknowledgement never submit orders.
"""
from __future__ import annotations

import json
import math
import uuid
from datetime import datetime, timezone
from typing import Any

from app.db.database import get_connection
from app.live.accounts import get_profile_broker
from app.live.bridge import get_bridge_status

SIGNAL_STATES = {"QUEUED", "DELIVERED", "ACKNOWLEDGED", "REJECTED", "EXPIRED"}
ACK_STATES = {"RECEIVED", "REJECTED"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def initialise_signal_delivery_schema() -> None:
    with get_connection() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS live_bridge_signals (
                signal_id TEXT PRIMARY KEY,
                profile_id TEXT NOT NULL,
                broker TEXT NOT NULL,
                account_id TEXT NOT NULL,
                setup_id TEXT NOT NULL,
                approval_ref TEXT NOT NULL,
                symbol TEXT NOT NULL CHECK(symbol IN ('EURUSD','XAUUSD')),
                direction TEXT NOT NULL CHECK(direction IN ('BUY','SELL')),
                timeframe TEXT NOT NULL,
                entry_price REAL NOT NULL,
                stop_loss REAL NOT NULL,
                target_1 REAL,
                target_2 REAL,
                target_3 REAL,
                score INTEGER NOT NULL,
                strategy_name TEXT NOT NULL,
                strategy_version TEXT NOT NULL,
                candle_timestamp TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('QUEUED','DELIVERED','ACKNOWLEDGED','REJECTED','EXPIRED')),
                delivery_count INTEGER NOT NULL DEFAULT 0,
                acknowledgement TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(profile_id, setup_id)
            )
        """)
        db.execute("""CREATE INDEX IF NOT EXISTS idx_live_bridge_signals_poll
            ON live_bridge_signals(profile_id, state, expires_at, created_at)""")


def publish_approved_signal(
    profile_id: str,
    setup: dict[str, Any],
    *,
    risk_approved: bool,
    approval_ref: str,
) -> dict[str, Any]:
    """Publish a setup only after an upstream risk gate explicitly approves it."""
    if risk_approved is not True or not approval_ref or len(approval_ref) > 160:
        raise ValueError("An explicit risk approval and approval reference are required.")
    binding = get_profile_broker(profile_id)
    if not binding.get("broker") or not binding.get("account_id"):
        raise ValueError("A broker account must be bound to the profile.")
    if setup.get("symbol") not in {"EURUSD", "XAUUSD"}:
        raise ValueError("Only EURUSD and XAUUSD can be delivered.")
    if setup.get("direction") not in {"BUY", "SELL"}:
        raise ValueError("Signal direction must be BUY or SELL.")
    if setup.get("status") not in {"PENDING", "ACTIVE"}:
        raise ValueError("Only pending or active research setups can be considered.")
    source = str(setup.get("source") or "")
    expected_source = f"mt5_ea:{str(binding['broker']).lower()}:{binding['account_id']}"
    if source != expected_source:
        raise ValueError("Setup market-data source does not match the selected MQL5 account.")
    expires_at = datetime.fromisoformat(str(setup["expires_at"]).replace("Z", "+00:00"))
    if expires_at.tzinfo is None:
        raise ValueError("Timezone-naive setups cannot be delivered.")
    expires_at = expires_at.astimezone(timezone.utc)
    if expires_at <= _now():
        raise ValueError("Expired setups cannot be delivered.")
    numeric = {}
    for field in ("entry_price", "stop_loss"):
        value = float(setup[field])
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{field} must be finite and positive.")
        numeric[field] = value
    direction = setup["direction"]
    if (direction == "BUY" and numeric["stop_loss"] >= numeric["entry_price"]) or (
        direction == "SELL" and numeric["stop_loss"] <= numeric["entry_price"]
    ):
        raise ValueError("Stop loss is on the wrong side of entry.")
    for field in ("target_1", "target_2", "target_3"):
        target = setup.get(field)
        if target is None:
            continue
        target = float(target)
        if not math.isfinite(target) or target <= 0:
            raise ValueError(f"{field} must be finite and positive.")
        if (direction == "BUY" and target <= numeric["entry_price"]) or (
            direction == "SELL" and target >= numeric["entry_price"]
        ):
            raise ValueError(f"{field} is on the wrong side of entry.")
    now = _now().isoformat()
    signal_id = uuid.uuid4().hex
    with get_connection() as db:
        db.execute("""
            INSERT OR IGNORE INTO live_bridge_signals (
                signal_id, profile_id, broker, account_id, setup_id, approval_ref,
                symbol, direction, timeframe, entry_price, stop_loss,
                target_1, target_2, target_3, score, strategy_name,
                strategy_version, candle_timestamp, expires_at, state,
                created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            signal_id, profile_id, binding["broker"], str(binding["account_id"]),
            str(setup["id"]), approval_ref, setup["symbol"], direction,
            str(setup["timeframe"]), numeric["entry_price"], numeric["stop_loss"],
            setup.get("target_1"), setup.get("target_2"), setup.get("target_3"),
            int(setup.get("score") or 0), str(setup.get("strategy_name") or ""),
            str(setup.get("strategy_version") or ""),
            str(setup.get("candle_timestamp") or ""), expires_at.isoformat(),
            "QUEUED", now, now,
        ))
        row = db.execute(
            "SELECT * FROM live_bridge_signals WHERE profile_id=? AND setup_id=?",
            (profile_id, str(setup["id"])),
        ).fetchone()
    return dict(row)


def poll_signals(profile_id: str, *, limit: int = 10) -> dict[str, Any]:
    if limit < 1 or limit > 20:
        raise ValueError("Signal poll limit must be between 1 and 20.")
    binding = get_profile_broker(profile_id)
    bridge = get_bridge_status(profile_id)
    if (
        not binding.get("broker") or not binding.get("account_id")
        or bridge.get("connected") is not True
        or bridge.get("authenticated") is not True
        or bridge.get("broker") != binding["broker"]
        or str(bridge.get("account_id") or "") != str(binding["account_id"])
    ):
        raise ValueError("A fresh authenticated MT5 connection matching this profile is required.")
    now = _now().isoformat()
    with get_connection() as db:
        db.execute("""
            UPDATE live_bridge_signals SET state='EXPIRED', updated_at=?
            WHERE profile_id=? AND state IN ('QUEUED','DELIVERED') AND expires_at<=?
        """, (now, profile_id, now))
        rows = db.execute("""
            SELECT * FROM live_bridge_signals
            WHERE profile_id=? AND state IN ('QUEUED','DELIVERED')
              AND expires_at>? ORDER BY created_at ASC LIMIT ?
        """, (profile_id, now, limit)).fetchall()
        for row in rows:
            db.execute("""
                UPDATE live_bridge_signals
                SET state='DELIVERED', delivery_count=delivery_count+1, updated_at=?
                WHERE signal_id=? AND state IN ('QUEUED','DELIVERED')
            """, (now, row["signal_id"]))
        signals = []
        for row in rows:
            item = dict(row)
            signals.append({
                "signal_id": item["signal_id"],
                "setup_id": item["setup_id"],
                "broker": item["broker"],
                "account_id": item["account_id"],
                "risk_approved": True,
                "symbol": item["symbol"],
                "direction": item["direction"],
                "timeframe": item["timeframe"],
                "entry_price": item["entry_price"],
                "stop_loss": item["stop_loss"],
                "target_1": item["target_1"],
                "target_2": item["target_2"],
                "target_3": item["target_3"],
                "score": item["score"],
                "strategy_name": item["strategy_name"],
                "strategy_version": item["strategy_version"],
                "candle_timestamp": item["candle_timestamp"],
                "expires_at": item["expires_at"],
                "state": "DELIVERED",
                "delivery_count": int(item["delivery_count"]) + 1,
            })
    return {
        "status": "success",
        "profile_id": profile_id,
        "signals": signals,
        "count": len(signals),
        "order_submission_enabled": False,
    }


def acknowledge_signal(
    profile_id: str, signal_id: str, *, outcome: str, reason: str = ""
) -> dict[str, Any]:
    if outcome not in ACK_STATES:
        raise ValueError("Acknowledgement outcome must be RECEIVED or REJECTED.")
    if len(reason) > 240:
        raise ValueError("Acknowledgement reason is too long.")
    now = _now().isoformat()
    state = "ACKNOWLEDGED" if outcome == "RECEIVED" else "REJECTED"
    with get_connection() as db:
        row = db.execute(
            "SELECT * FROM live_bridge_signals WHERE profile_id=? AND signal_id=?",
            (profile_id, signal_id),
        ).fetchone()
        if row is None:
            raise ValueError("Signal does not exist for this profile.")
        if row["state"] in {"ACKNOWLEDGED", "REJECTED", "EXPIRED"}:
            if row["state"] == state:
                return {"signal_id": signal_id, "state": row["state"], "idempotent": True}
            raise ValueError("Signal is already in a terminal state.")
        if row["state"] != "DELIVERED":
            raise ValueError("Signal must be delivered before it can be acknowledged.")
        if row["expires_at"] <= now:
            db.execute(
                "UPDATE live_bridge_signals SET state='EXPIRED', updated_at=? WHERE signal_id=?",
                (now, signal_id),
            )
            return {"signal_id": signal_id, "state": "EXPIRED", "idempotent": False}
        db.execute("""
            UPDATE live_bridge_signals SET state=?, acknowledgement=?, updated_at=?
            WHERE signal_id=?
        """, (state, json.dumps({"outcome": outcome, "reason": reason}), now, signal_id))
    return {"signal_id": signal_id, "state": state, "idempotent": False}

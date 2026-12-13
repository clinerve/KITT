"""Account-isolated, versioned learning observations for verified Long outcomes.

These records are deliberately separate from virtual DEMO learning and generic
historical execution. Each corrected broker statement creates a new version;
older observations remain auditable but are no longer current.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from typing import Any, Callable

from app.db.database import get_connection


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def record_verified_long_outcomes(
    profile_id: str,
    broker: str,
    account_id: str,
    server_name: str,
    account_mode: str,
    *,
    connection_factory: Callable = get_connection,
) -> dict[str, Any]:
    """Ingest closed ledger rows only; idempotent per account and P/L version."""
    identity = (profile_id, broker, account_id, server_name)
    if not all(isinstance(value, str) and value.strip() for value in identity):
        raise ValueError("A complete Long account identity is required.")
    mode = str(account_mode or "").upper()
    if mode not in {"DEMO", "REAL"}:
        raise ValueError("Long outcome ingestion requires a verified DEMO or REAL account mode.")

    with connection_factory() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS long_learning_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            profile_id TEXT NOT NULL,
            broker TEXT NOT NULL,
            broker_account_id TEXT NOT NULL,
            server_name TEXT NOT NULL,
            position_id TEXT NOT NULL,
            account_mode TEXT NOT NULL CHECK(account_mode IN ('DEMO','REAL')),
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,
            volume REAL NOT NULL,
            entry_price REAL NOT NULL,
            gross_pnl REAL NOT NULL,
            commission REAL NOT NULL,
            swap REAL NOT NULL,
            fees REAL NOT NULL,
            net_pnl REAL NOT NULL,
            outcome TEXT NOT NULL CHECK(outcome IN ('win','loss','breakeven')),
            opened_at TEXT NOT NULL,
            closed_at TEXT NOT NULL,
            outcome_fingerprint TEXT NOT NULL,
            is_current INTEGER NOT NULL DEFAULT 1 CHECK(is_current IN (0,1)),
            feature_snapshot TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(profile_id, broker, broker_account_id, server_name, position_id, outcome_fingerprint)
        );
        CREATE INDEX IF NOT EXISTS idx_long_learning_account_current
        ON long_learning_records(profile_id, broker, broker_account_id, server_name, is_current);
        """)
        rows = db.execute("""
            SELECT position_ticket, symbol, direction, original_volume AS volume, entry_price,
                   gross_pnl, commission, swap, fees, net_pnl, opened_at, closed_at
            FROM long_trading_position_ledger
            WHERE profile_id=? AND broker=? AND broker_account_id=?
              AND lower(server_name)=lower(?) AND status='CLOSED'
              AND closed_at IS NOT NULL AND original_volume>0
            ORDER BY closed_at, position_ticket
        """, identity).fetchall()

        recorded = 0
        unchanged = 0
        for row in rows:
            item = dict(row)
            numeric_fields = ("volume", "entry_price", "gross_pnl", "commission", "swap", "fees", "net_pnl")
            try:
                numeric = {key: float(item[key]) for key in numeric_fields}
            except (TypeError, ValueError, OverflowError) as error:
                raise ValueError("Closed Long ledger outcome contains invalid numeric data.") from error
            if not all(math.isfinite(value) for value in numeric.values()):
                raise ValueError("Closed Long ledger outcome contains non-finite numeric data.")
            if numeric["volume"] <= 0 or numeric["entry_price"] <= 0:
                raise ValueError("Closed Long ledger outcome has invalid volume or entry price.")
            net = numeric["net_pnl"]
            outcome = "win" if net > 0 else "loss" if net < 0 else "breakeven"
            features = {
                "source": "verified_broker_long_ledger",
                "account_mode": mode,
                "symbol": item["symbol"],
                "side": item["direction"],
                **numeric,
                "opened_at": item["opened_at"],
                "closed_at": item["closed_at"],
            }
            canonical = json.dumps(features, sort_keys=True, separators=(",", ":"), allow_nan=False)
            fingerprint = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
            position_id = str(item["position_ticket"])
            existing = db.execute("""
                SELECT id FROM long_learning_records
                WHERE profile_id=? AND broker=? AND broker_account_id=?
                  AND lower(server_name)=lower(?) AND position_id=? AND outcome_fingerprint=?
            """, (*identity, position_id, fingerprint)).fetchone()
            if existing:
                unchanged += 1
                continue
            db.execute("""
                UPDATE long_learning_records SET is_current=0
                WHERE profile_id=? AND broker=? AND broker_account_id=?
                  AND lower(server_name)=lower(?) AND position_id=? AND is_current=1
            """, (*identity, position_id))
            db.execute("""
                INSERT INTO long_learning_records (
                    profile_id,broker,broker_account_id,server_name,position_id,account_mode,
                    symbol,side,volume,entry_price,gross_pnl,commission,swap,fees,net_pnl,
                    outcome,opened_at,closed_at,outcome_fingerprint,is_current,feature_snapshot,created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (
                *identity, position_id, mode, item["symbol"], item["direction"],
                numeric["volume"], numeric["entry_price"], numeric["gross_pnl"],
                numeric["commission"], numeric["swap"], numeric["fees"], net, outcome,
                str(item["opened_at"]), str(item["closed_at"]), fingerprint, 1,
                canonical, _now(),
            ))
            recorded += 1

    return {"status": "completed", "source": "broker_long", "account_mode": mode,
            "checked": len(rows), "recorded": recorded, "unchanged": unchanged}

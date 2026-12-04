
from __future__ import annotations

import json
import sqlite3
import uuid

from datetime import datetime, timezone
from pathlib import Path

from app.services.trading_control import autonomous_demo_allowed
from app.services.demo_risk import assess_demo_position
from app.services.demo_account import open_simulated_position
from app.services.activity_log import record_activity


ROOT = Path(__file__).resolve().parents[2]
DATABASE_PATH = ROOT / "storage" / "kitt.db"


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def connect():
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)

    db = sqlite3.connect(
        str(DATABASE_PATH),
        timeout=20,
    )
    db.row_factory = sqlite3.Row
    return db


def initialise_queue_schema():
    with connect() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS kitt_demo_queue (
                id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL,
                symbol TEXT NOT NULL,
                direction TEXT NOT NULL,
                quantity REAL NOT NULL,
                entry_price REAL NOT NULL,
                stop_loss REAL NOT NULL,
                target_price REAL,
                leverage INTEGER NOT NULL,
                status TEXT NOT NULL,
                rejection_reason TEXT,
                position_id TEXT,
                request_data TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )

        db.commit()


def submit_demo_request(
    account_id: str,
    symbol: str,
    direction: str,
    quantity: float,
    entry_price: float,
    stop_loss: float,
    leverage: int,
    target_price: float | None = None,
):
    initialise_queue_schema()

    request_id = str(uuid.uuid4())
    timestamp = now_iso()

    payload = {
        "symbol": symbol.upper(),
        "direction": direction.upper(),
        "quantity": quantity,
        "entry_price": entry_price,
        "stop_loss": stop_loss,
        "target_price": target_price,
        "leverage": leverage,
    }

    with connect() as db:
        db.execute(
            """
            INSERT INTO kitt_demo_queue (
                id, account_id, symbol, direction,
                quantity, entry_price, stop_loss,
                target_price, leverage, status,
                request_data, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'RECEIVED', ?, ?, ?)
            """,
            (
                request_id,
                account_id,
                payload["symbol"],
                payload["direction"],
                quantity,
                entry_price,
                stop_loss,
                target_price,
                leverage,
                json.dumps(payload),
                timestamp,
                timestamp,
            ),
        )
        db.commit()

    record_activity(
        category="QUEUE",
        event="DEMO_REQUEST_RECEIVED",
        message="A virtual position request was received.",
        reference_id=request_id,
        symbol=payload["symbol"],
        details=payload,
    )

    return process_demo_request(request_id)


def process_demo_request(request_id: str):
    initialise_queue_schema()

    with connect() as db:
        row = db.execute(
            """
            SELECT * FROM kitt_demo_queue
            WHERE id = ?
            """,
            (request_id,),
        ).fetchone()

    if not row:
        raise ValueError("Queue request not found.")

    request = dict(row)

    if request["status"] != "RECEIVED":
        return request

    if not autonomous_demo_allowed():
        reason = (
            "Autonomous Demo permission is disabled. "
            "KITT remains in Monitor Only mode."
        )

        update_queue_status(
            request_id,
            "REJECTED",
            reason,
        )

        record_activity(
            category="CONTROL",
            event="DEMO_REQUEST_REJECTED",
            severity="WARNING",
            message=reason,
            reference_id=request_id,
        )

        return {
            "id": request_id,
            "status": "REJECTED",
            "reason": reason,
        }

    assessment = assess_demo_position(
        account_id=request["account_id"],
        symbol=request["symbol"],
        direction=request["direction"],
        quantity=request["quantity"],
        entry_price=request["entry_price"],
        stop_loss=request["stop_loss"],
        leverage=request["leverage"],
    )

    if not assessment["approved"]:
        reason = assessment["reason"]

        update_queue_status(
            request_id,
            "REJECTED",
            reason,
        )

        record_activity(
            category="RISK",
            event="DEMO_REQUEST_RISK_REJECTED",
            severity="WARNING",
            symbol=request["symbol"],
            reference_id=request_id,
            message=reason,
            details=assessment,
        )

        return {
            "id": request_id,
            "status": "REJECTED",
            "risk_assessment": assessment,
        }

    result = open_simulated_position(
        account_id=request["account_id"],
        symbol=request["symbol"],
        direction=request["direction"],
        quantity=request["quantity"],
        entry_price=request["entry_price"],
        leverage=request["leverage"],
        stop_loss=request["stop_loss"],
        target_price=request["target_price"],
    )

    position_id = result["position_id"]

    update_queue_status(
        request_id,
        "PROCESSED",
        None,
        position_id,
    )

    record_activity(
        category="EXECUTION",
        event="DEMO_POSITION_OPENED",
        severity="SUCCESS",
        symbol=request["symbol"],
        reference_id=position_id,
        message="A virtual demo position was opened.",
        details=result,
    )

    return {
        "id": request_id,
        "status": "PROCESSED",
        "position": result,
        "risk_assessment": assessment,
    }


def update_queue_status(
    request_id: str,
    status: str,
    reason: str | None = None,
    position_id: str | None = None,
):
    with connect() as db:
        db.execute(
            """
            UPDATE kitt_demo_queue
            SET status = ?,
                rejection_reason = ?,
                position_id = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                status,
                reason,
                position_id,
                now_iso(),
                request_id,
            ),
        )
        db.commit()


def list_queue(
    account_id: str | None = None,
    limit: int = 100,
):
    initialise_queue_schema()

    with connect() as db:
        if account_id:
            rows = db.execute(
                """
                SELECT * FROM kitt_demo_queue
                WHERE account_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (account_id, min(max(limit, 1), 500)),
            ).fetchall()
        else:
            rows = db.execute(
                """
                SELECT * FROM kitt_demo_queue
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (min(max(limit, 1), 500),),
            ).fetchall()

    return [dict(row) for row in rows]


from __future__ import annotations

import json
import math
import sqlite3
import uuid

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.services.trading_control import autonomous_demo_allowed
from app.services.demo_risk import assess_demo_position
from app.services.demo_account import open_simulated_position, list_demo_positions
from app.services.activity_log import record_activity


ROOT = Path(__file__).resolve().parents[2]
DATABASE_PATH = ROOT / "storage" / "kitt.db"

TERMINAL_STATUSES = {
    "PROCESSED",
    "REJECTED",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect() -> sqlite3.Connection:
    DATABASE_PATH.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    db = sqlite3.connect(
        str(DATABASE_PATH),
        timeout=20,
    )
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA busy_timeout = 20000")
    return db


def initialise_queue_schema() -> None:
    with connect() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS kitt_demo_queue (
                id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL,
                symbol TEXT NOT NULL,
                direction TEXT NOT NULL,
                quantity REAL NOT NULL,
                quantity_unit TEXT NOT NULL DEFAULT 'UNITS',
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

        columns = {
            row["name"]
            for row in db.execute("PRAGMA table_info(kitt_demo_queue)").fetchall()
        }
        if "setup_id" not in columns:
            db.execute("ALTER TABLE kitt_demo_queue ADD COLUMN setup_id TEXT")
        if "attempt" not in columns:
            db.execute(
                "ALTER TABLE kitt_demo_queue ADD COLUMN attempt INTEGER NOT NULL DEFAULT 1"
            )
        if "quick_session_id" not in columns:
            db.execute("ALTER TABLE kitt_demo_queue ADD COLUMN quick_session_id TEXT")
        if "quantity_unit" not in columns:
            db.execute("ALTER TABLE kitt_demo_queue ADD COLUMN quantity_unit TEXT NOT NULL DEFAULT 'UNITS'")

        # Keep every rejected attempt for audit while allowing an explicit,
        # separately identified retry. One setup may have only one row per attempt.
        db.execute("DROP INDEX IF EXISTS idx_kitt_demo_queue_setup_unique")
        db.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS
            idx_kitt_demo_queue_setup_attempt
            ON kitt_demo_queue(setup_id, attempt)
            WHERE setup_id IS NOT NULL
            """
        )

        db.execute(
            """
            CREATE INDEX IF NOT EXISTS
            idx_kitt_demo_queue_account_created
            ON kitt_demo_queue(account_id, created_at)
            """
        )
        db.execute(
            """
            CREATE INDEX IF NOT EXISTS
            idx_kitt_demo_queue_status
            ON kitt_demo_queue(status, created_at)
            """
        )


def submit_demo_request(
    account_id: str,
    symbol: str,
    direction: str,
    quantity: float,
    entry_price: float,
    stop_loss: float,
    leverage: int,
    target_price: float | None = None,
    setup_id: str | None = None,
    retry_rejected: bool = False,
    quick_session_id: str | None = None,
    quantity_unit: str = "UNITS",
) -> dict[str, Any]:
    initialise_queue_schema()

    if not account_id:
        raise ValueError("A demo account ID is required.")

    symbol = str(symbol).upper().strip()
    direction = str(direction).upper().strip()

    if symbol not in {"EURUSD", "XAUUSD"}:
        raise ValueError("Unsupported demo instrument.")

    if direction not in {"BUY", "SELL"}:
        raise ValueError("Direction must be BUY or SELL.")

    values = {
        "quantity": float(quantity),
        "entry_price": float(entry_price),
        "stop_loss": float(stop_loss),
        "leverage": int(leverage),
    }
    if any(not math.isfinite(value) or value <= 0 for value in values.values()):
        raise ValueError("Position values must be finite and positive.")

    target = float(target_price) if target_price is not None else None
    if target is not None and (not math.isfinite(target) or target <= 0):
        raise ValueError("Target price must be finite and positive.")

    if direction == "BUY":
        if values["stop_loss"] >= values["entry_price"]:
            raise ValueError("A BUY stop-loss must be below its entry price.")
        if target is not None and target <= values["entry_price"]:
            raise ValueError("A BUY target must be above its entry price.")
    else:
        if values["stop_loss"] <= values["entry_price"]:
            raise ValueError("A SELL stop-loss must be above its entry price.")
        if target is not None and target >= values["entry_price"]:
            raise ValueError("A SELL target must be below its entry price.")

    if setup_id is not None:
        setup_id = str(setup_id).strip()
        if not setup_id or len(setup_id) > 128:
            raise ValueError("A valid setup ID is required.")

    if not isinstance(retry_rejected, bool):
        raise ValueError("retry_rejected must be a boolean.")
    if quick_session_id is not None and (
        not isinstance(quick_session_id, str) or not quick_session_id.strip()
    ):
        raise ValueError("A valid Quick Trading session ID is required.")
    if quick_session_id is not None and setup_id is None:
        raise ValueError("Quick Trading session dispatch requires a persisted setup ID.")
    quantity_unit = str(quantity_unit or "").strip().upper()
    if quantity_unit not in {"LOTS", "UNITS"}:
        raise ValueError("Quantity unit must be LOTS or UNITS.")

    request_id = str(uuid.uuid4())
    timestamp = now_iso()
    attempt = 1

    payload = {
        "symbol": symbol,
        "direction": direction,
        **values,
        "target_price": target,
        "setup_id": setup_id,
        "quick_session_id": quick_session_id,
        "quantity_unit": quantity_unit,
    }

    with connect() as db:
        if setup_id is not None:
            row = db.execute(
                """
                SELECT * FROM kitt_demo_queue
                WHERE setup_id = ?
                ORDER BY attempt DESC, created_at DESC
                LIMIT 1
                """,
                (setup_id,),
            ).fetchone()
            if retry_rejected and row is None:
                raise ValueError("This setup was not already submitted; a retry requires a previous REJECTED attempt.")
            if row:
                if row["status"] != "REJECTED" or not retry_rejected:
                    return {
                        "id": row["id"],
                        "status": row["status"],
                        "position_id": row["position_id"],
                        "attempt": row["attempt"],
                        "duplicate": True,
                        "reason": "This setup already has a non-retryable queue record. Use the explicit retry action only after a rejection.",
                    }
                attempt = int(row["attempt"]) + 1

        payload["attempt"] = attempt
        cursor = db.execute(
            """
            INSERT OR IGNORE INTO kitt_demo_queue (
                id, account_id, symbol, direction,
                quantity, quantity_unit, entry_price, stop_loss,
                target_price, leverage, status, setup_id, attempt, quick_session_id,
                request_data, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'RECEIVED', ?, ?, ?, ?, ?, ?)
            """,
            (
                request_id,
                account_id,
                symbol,
                direction,
                values["quantity"],
                quantity_unit,
                values["entry_price"],
                values["stop_loss"],
                payload["target_price"],
                values["leverage"],
                setup_id,
                attempt,
                quick_session_id,
                json.dumps(payload, sort_keys=True),
                timestamp,
                timestamp,
            ),
        )

        if cursor.rowcount != 1:
            row = db.execute(
                """
                SELECT * FROM kitt_demo_queue
                WHERE setup_id = ? AND attempt = ?
                """,
                (setup_id, attempt),
            ).fetchone()
            if row:
                return {
                    "id": row["id"],
                    "status": row["status"],
                    "position_id": row["position_id"],
                    "attempt": row["attempt"],
                    "duplicate": True,
                    "reason": "This setup attempt was already submitted.",
                }

    record_activity(
        category="DEMO",
        event="DEMO_REQUEST_RECEIVED",
        message="A simulated position request was received.",
        reference_id=request_id,
        symbol=symbol,
        details=payload,
    )

    return process_demo_request(request_id)


def submit_demo_setup(
    setup_id: str,
    quantity: float,
    leverage: int,
    account_id: str | None = None,
    retry_rejected: bool = False,
    quick_session_id: str | None = None,
    expected_source: str | None = None,
) -> dict[str, Any]:
    """Convert one PENDING research setup into one idempotent virtual-demo request."""
    from app.services.setup_engine import get_setup
    from app.services.demo_account import get_account

    setup = get_setup(setup_id)
    if not setup:
        raise ValueError("Research setup not found.")
    if setup.get("status") != "PENDING":
        raise ValueError("Only a PENDING research setup can enter demo simulation.")
    if quick_session_id is not None and (
        not isinstance(expected_source, str)
        or not expected_source.strip()
        or setup.get("source") != expected_source
    ):
        raise ValueError("Quick Trading setup source does not match the authenticated market feed.")
    if not autonomous_demo_allowed():
        raise ValueError(
            "Autonomous Demo permission is disabled; the setup was not queued."
        )
    if retry_rejected:
        initialise_queue_schema()
        with connect() as db:
            previous = db.execute(
                """
                SELECT status FROM kitt_demo_queue
                WHERE setup_id = ?
                ORDER BY attempt DESC, created_at DESC
                LIMIT 1
                """,
                (setup_id,),
            ).fetchone()
        if not previous or previous["status"] != "REJECTED":
            raise ValueError("Only a previously REJECTED demo attempt can be retried.")

    account = get_account(account_id)
    if not account or not account.get("enabled"):
        raise ValueError("An active demo account is required.")
    if quick_session_id is not None:
        from app.services.quick_trading import get_quick_session
        session = get_quick_session(quick_session_id)
        if session is None:
            raise ValueError("Quick Trading session was not found.")
        if session.get("status") != "RUNNING" or session.get("execution_mode") != "VIRTUAL_DEMO":
            raise ValueError("Only a RUNNING VIRTUAL_DEMO session can dispatch virtual positions.")
        if session.get("account_id") != account["id"]:
            raise ValueError("Quick Trading session and virtual demo account do not match.")

    from app.services.demo_sizing_profile import get_profile
    try:
        profile = get_profile(account["id"])
    except ValueError:
        profile = None
    if quick_session_id is not None and (
        not profile or not profile.get("enabled")
    ):
        raise ValueError("Quick Trading requires an enabled DEMO sizing profile.")
    if profile and profile.get("enabled"):
        quantity = float(profile["quantity"])
        leverage = int(profile["leverage"])

    return submit_demo_request(
        account_id=account["id"],
        symbol=setup["symbol"],
        direction=setup["direction"],
        quantity=quantity,
        entry_price=setup["entry_price"],
        stop_loss=setup["stop_loss"],
        leverage=leverage,
        target_price=setup.get("target_1"),
        setup_id=setup_id,
        retry_rejected=retry_rejected,
        quick_session_id=quick_session_id,
        quantity_unit="LOTS",
    )



def dispatch_research_setup_to_demo_if_enabled(
    setup: dict[str, Any] | None, *, source: str | None = None,
) -> dict[str, Any]:
    """Dispatch one new setup only under explicit autonomous DEMO controls."""
    if not isinstance(setup, dict) or not setup.get("id") or setup.get("status") != "PENDING":
        return {"status": "skipped", "reason": "Only a persisted PENDING setup is eligible."}
    if not autonomous_demo_allowed():
        return {"status": "permission_disabled", "broker_orders_enabled": False}

    from app.services.demo_account import get_account
    from app.services.demo_sizing_profile import get_profile

    account = get_account()
    if not account or not account.get("enabled"):
        return {"status": "no_active_demo_account", "broker_orders_enabled": False}

    quick_session_id = None
    expected_source = None
    from app.services.quick_trading import get_active_quick_session
    active_session = get_active_quick_session(account["id"])
    if active_session:
        if active_session.get("execution_mode") == "BROKER_MONITOR_ONLY":
            return {
                "status": "broker_monitor_session_active",
                "session_id": active_session["id"],
                "broker_orders_enabled": False,
            }
        if active_session.get("status") != "RUNNING":
            return {
                "status": "quick_session_closing",
                "session_id": active_session["id"],
                "broker_orders_enabled": False,
            }
        quick_session_id = active_session["id"]
        expected_source = source or setup.get("source")
        if not expected_source or setup.get("source") != expected_source:
            return {
                "status": "market_source_mismatch",
                "setup_source": setup.get("source"),
                "selected_source": expected_source,
                "broker_orders_enabled": False,
            }
        from app.services.quick_demo_runtime import quick_demo_session_feed_ready
        feed_ready, feed_report = quick_demo_session_feed_ready(
            quick_session_id, source=expected_source,
        )
        if not feed_ready:
            return {
                "status": "session_positions_unmonitored",
                "session_id": quick_session_id,
                "feeds": feed_report,
                "broker_orders_enabled": False,
            }

    try:
        profile = get_profile(account["id"])
    except ValueError as error:
        return {"status": "sizing_profile_unavailable", "reason": str(error)}
    if not profile.get("enabled"):
        return {"status": "sizing_profile_disabled", "broker_orders_enabled": False}

    result = submit_demo_setup(
        setup_id=setup["id"],
        quantity=float(profile["quantity"]),
        leverage=int(profile["leverage"]),
        account_id=account["id"],
        quick_session_id=quick_session_id,
        expected_source=expected_source,
    )
    return {
        "status": "dispatched" if result.get("status") in {"PROCESSED", "RECEIVED"} else "rejected",
        "setup_id": setup["id"],
        "account_id": account["id"],
        "result": result,
        "execution_mode": "VIRTUAL_DEMO_ONLY",
        "quick_session_id": quick_session_id,
        "broker_orders_enabled": False,
    }


def dispatch_pending_setups(
    quantity: float,
    leverage: int,
    account_id: str | None = None,
    limit: int = 20,
    quick_session_id: str | None = None,
) -> dict[str, Any]:
    """Dispatch each current PENDING setup once, with independent risk checks."""
    from app.services.setup_engine import list_setups

    if not autonomous_demo_allowed():
        raise ValueError("Autonomous Demo permission is disabled.")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise ValueError("Dispatch limit must be between 1 and 100.")

    from app.services.demo_account import get_account
    profile_account_id = account_id
    if not profile_account_id:
        current_account = get_account()
        profile_account_id = current_account.get("id") if current_account else None

    if profile_account_id:
        from app.services.demo_sizing_profile import get_profile
        try:
            profile = get_profile(profile_account_id)
        except ValueError:
            profile = None
        if profile and profile.get("enabled"):
            limit = min(limit, int(profile["max_setups_per_cycle"]))

    setups = list_setups(status="PENDING", limit=limit)
    results = []
    for setup in setups:
        try:
            results.append(
                submit_demo_setup(
                    setup_id=setup["id"],
                    quantity=quantity,
                    leverage=leverage,
                    account_id=account_id,
                    quick_session_id=quick_session_id,
                )
            )
        except ValueError as error:
            results.append({
                "setup_id": setup.get("id"),
                "status": "NOT_DISPATCHED",
                "reason": str(error),
            })

    return {
        "status": "completed",
        "considered": len(setups),
        "processed": sum(item.get("status") == "PROCESSED" for item in results),
        "rejected": sum(item.get("status") == "REJECTED" for item in results),
        "duplicates": sum(item.get("duplicate") is True for item in results),
        "results": results,
        "execution_mode": "VIRTUAL_DEMO_ONLY",
        "broker_orders_enabled": False,
    }


def _claim_request(request_id: str) -> dict[str, Any] | None:
    """
    Atomically claims a request. Only one worker can change
    RECEIVED to PROCESSING.
    """
    with connect() as db:
        cursor = db.execute(
            """
            UPDATE kitt_demo_queue
            SET status = 'PROCESSING',
                updated_at = ?
            WHERE id = ?
              AND status = 'RECEIVED'
            """,
            (now_iso(), request_id),
        )

        if cursor.rowcount != 1:
            row = db.execute(
                """
                SELECT * FROM kitt_demo_queue
                WHERE id = ?
                """,
                (request_id,),
            ).fetchone()

            return dict(row) if row else None

        row = db.execute(
            """
            SELECT * FROM kitt_demo_queue
            WHERE id = ?
            """,
            (request_id,),
        ).fetchone()

        return dict(row) if row else None


def _reject(
    request_id: str,
    reason: str,
    category: str = "RISK",
    event: str = "DEMO_REQUEST_REJECTED",
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    update_queue_status(
        request_id,
        "REJECTED",
        reason,
    )

    record_activity(
        category=category,
        event=event,
        severity="WARNING",
        message=reason,
        reference_id=request_id,
        details=details or {},
    )

    return {
        "id": request_id,
        "status": "REJECTED",
        "reason": reason,
    }


def process_demo_request(request_id: str) -> dict[str, Any]:
    initialise_queue_schema()

    request = _claim_request(request_id)

    if not request:
        raise ValueError("Queue request not found.")

    if request["status"] != "PROCESSING":
        return request

    try:
        if not autonomous_demo_allowed():
            return _reject(
                request_id,
                (
                    "Autonomous Demo permission is disabled. "
                    "KITT remains in Monitor Only mode."
                ),
                category="DEMO",
            )

        from app.services.demo_sizing_profile import get_profile
        try:
            profile = get_profile(request["account_id"])
        except ValueError:
            profile = None

        max_open_positions = None
        if profile and profile.get("enabled"):
            max_open_positions = int(profile["max_concurrent_positions"])
            if (
                abs(float(request["quantity"]) - float(profile["quantity"])) > 1e-9
                or int(request["leverage"]) != int(profile["leverage"])
                or request.get("quantity_unit") != "LOTS"
            ):
                return _reject(
                    request_id,
                    "The request does not match the enabled DEMO sizing profile.",
                    category="RISK",
                    event="DEMO_REQUEST_PROFILE_MISMATCH",
                    details={"profile_account_id": request["account_id"]},
                )

            open_positions = list_demo_positions(request["account_id"], "OPEN")
            if len(open_positions) >= int(profile["max_concurrent_positions"]):
                return _reject(
                    request_id,
                    "The enabled DEMO sizing profile's concurrent-position limit has been reached.",
                    category="RISK",
                    event="DEMO_POSITION_LIMIT_REACHED",
                    details={
                        "open_positions": len(open_positions),
                        "maximum": int(profile["max_concurrent_positions"]),
                    },
                )

        assessment = assess_demo_position(
            account_id=request["account_id"],
            symbol=request["symbol"],
            direction=request["direction"],
            quantity=request["quantity"],
            entry_price=request["entry_price"],
            stop_loss=request["stop_loss"],
            leverage=request["leverage"],
            quantity_unit=request.get("quantity_unit", "UNITS"),
        )

        if not assessment.get("approved"):
            reason = assessment.get(
                "reason",
                "The demo risk assessment rejected this request.",
            )
            return _reject(
                request_id,
                reason,
                category="RISK",
                event="DEMO_REQUEST_RISK_REJECTED",
                details=assessment,
            )

        result = open_simulated_position(
            account_id=request["account_id"],
            symbol=request["symbol"],
            direction=request["direction"],
            quantity=request["quantity"],
            entry_price=request["entry_price"],
            leverage=request["leverage"],
            stop_loss=request["stop_loss"],
            target_price=request["target_price"],
            max_open_positions=max_open_positions,
            quick_session_id=request.get("quick_session_id"),
            setup_id=request.get("setup_id"),
            quantity_unit=request.get("quantity_unit", "UNITS"),
        )

        position_id = result["position_id"]

        update_queue_status(
            request_id,
            "PROCESSED",
            None,
            position_id,
        )

        if request.get("setup_id"):
            try:
                from app.services.setup_lifecycle import transition_setup

                transition_setup(
                    request["setup_id"],
                    "ACTIVE",
                    "A virtual demo position was opened for this research setup.",
                )
            except Exception as lifecycle_error:
                record_activity(
                    category="SYSTEM",
                    event="DEMO_SETUP_LIFECYCLE_SYNC_FAILED",
                    severity="WARNING",
                    message="The simulated position opened, but setup lifecycle synchronisation failed.",
                    reference_id=request["setup_id"],
                    details={"error": str(lifecycle_error)[:160]},
                )

        record_activity(
            category="DEMO",
            event="SIMULATED_POSITION_OPENED",
            severity="SUCCESS",
            symbol=request["symbol"],
            reference_id=position_id,
            message="A simulated demo position was opened.",
            details={
                "queue_id": request_id,
                "position": result,
                "risk_assessment": assessment,
            },
        )

        return {
            "id": request_id,
            "status": "PROCESSED",
            "position_id": position_id,
            "position": result,
            "risk_assessment": assessment,
        }

    except ValueError as error:
        return _reject(
            request_id,
            str(error),
            category="RISK",
            event="DEMO_REQUEST_VALIDATION_FAILED",
        )

    except Exception as error:
        reason = (
            "The simulated request could not be completed. "
            f"Internal error: {str(error)[:160]}"
        )
        return _reject(
            request_id,
            reason,
            category="SYSTEM",
            event="DEMO_REQUEST_PROCESSING_FAILED",
        )


def update_queue_status(
    request_id: str,
    status: str,
    reason: str | None = None,
    position_id: str | None = None,
) -> None:
    allowed = {
        "RECEIVED",
        "PROCESSING",
        "PROCESSED",
        "REJECTED",
    }

    if status not in allowed:
        raise ValueError("Invalid queue status.")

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


def list_queue(
    account_id: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    initialise_queue_schema()
    safe_limit = min(max(int(limit), 1), 500)

    with connect() as db:
        if account_id:
            rows = db.execute(
                """
                SELECT * FROM kitt_demo_queue
                WHERE account_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (account_id, safe_limit),
            ).fetchall()
        else:
            rows = db.execute(
                """
                SELECT * FROM kitt_demo_queue
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()

    return [dict(row) for row in rows]

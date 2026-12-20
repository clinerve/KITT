
from __future__ import annotations

import json
import math
import sqlite3
import uuid

from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DATABASE_PATH = ROOT / "storage" / "kitt.db"

SUPPORTED_SYMBOLS = {"EURUSD", "XAUUSD"}
SUPPORTED_CURRENCIES = {"USD", "EUR", "GBP", "NGN"}

DEFAULT_MAX_POSITION_RISK_PERCENT = 0.25
DEFAULT_MAX_DRAWDOWN_PERCENT = 10.0
DEMO_MAX_DAILY_LOSS_R = 3.0
DEMO_MAX_OPEN_RISK_R = 2.0
DEFAULT_CONTRACT_SIZES = {"EURUSD": 100_000.0, "XAUUSD": 100.0}


def resolve_demo_contract_size(symbol: str) -> tuple[float, str]:
    """Use authenticated broker contract metadata, with explicit standard fallbacks."""
    canonical = str(symbol or "").upper()
    if canonical not in SUPPORTED_SYMBOLS:
        raise ValueError("Unsupported instrument for contract-size resolution.")
    try:
        from app.live.accounts import get_profile_broker
        from app.live.bridge import get_bridge_status

        binding = get_profile_broker("default")
        snapshot = get_bridge_status("default")
        if (
            snapshot.get("connected") is True
            and snapshot.get("authenticated") is True
            and snapshot.get("broker") == str(binding.get("broker") or "").upper()
            and str(snapshot.get("account_id") or "") == str(binding.get("account_id") or "")
        ):
            instrument = next(
                (item for item in snapshot.get("instruments", [])
                 if isinstance(item, dict) and str(item.get("symbol") or "").upper() == canonical),
                None,
            )
            value = float(instrument.get("contract_size")) if instrument else 0.0
            if math.isfinite(value) and value > 0:
                return value, "AUTHENTICATED_BROKER_METADATA"
    except (KeyError, TypeError, ValueError, OverflowError):
        pass
    except Exception:
        # Virtual Demo can still run from imported historical data using the
        # documented standard contract size for the two supported instruments.
        pass
    return DEFAULT_CONTRACT_SIZES[canonical], "STANDARD_CONTRACT_FALLBACK"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect():
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(
        str(DATABASE_PATH),
        timeout=20,
    )

    connection.row_factory = sqlite3.Row
    # Journal mode is configured once by the central database initializer.
    # Changing it on every service connection can contend with concurrent writers.

    return connection


def initialise_demo_schema():
    with connect() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS kitt_demo_accounts (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                currency TEXT NOT NULL,
                starting_balance REAL NOT NULL,
                balance REAL NOT NULL,
                equity REAL NOT NULL,
                leverage_ceiling INTEGER NOT NULL,
                max_position_risk_percent REAL NOT NULL,
                max_drawdown_percent REAL NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )

        account_columns = {
            row["name"] for row in db.execute("PRAGMA table_info(kitt_demo_accounts)").fetchall()
        }
        if "peak_equity" not in account_columns:
            db.execute("ALTER TABLE kitt_demo_accounts ADD COLUMN peak_equity REAL NOT NULL DEFAULT 0")
        db.execute("""
            UPDATE kitt_demo_accounts
            SET peak_equity = MAX(peak_equity, starting_balance)
            WHERE peak_equity < starting_balance
        """)
        # Enforce the current virtual-account risk ceiling for existing accounts too.
        db.execute("""
            UPDATE kitt_demo_accounts
            SET max_position_risk_percent = 0.25
            WHERE max_position_risk_percent > 0.25
        """)

        db.execute(
            """
            CREATE TABLE IF NOT EXISTS kitt_demo_positions (
                id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL,
                symbol TEXT NOT NULL,
                direction TEXT NOT NULL,
                quantity REAL NOT NULL,
                quantity_unit TEXT NOT NULL DEFAULT 'UNITS',
                contract_size REAL NOT NULL DEFAULT 1.0,
                contract_size_source TEXT NOT NULL DEFAULT 'UNIT_QUANTITY',
                entry_price REAL NOT NULL,
                current_price REAL NOT NULL,
                stop_loss REAL,
                target_price REAL,
                leverage INTEGER NOT NULL,
                margin_used REAL NOT NULL,
                unrealised_pnl REAL NOT NULL DEFAULT 0,
                status TEXT NOT NULL,
                opened_at TEXT NOT NULL,
                closed_at TEXT,
                close_price REAL,
                realised_pnl REAL,
                FOREIGN KEY(account_id)
                    REFERENCES kitt_demo_accounts(id)
            )
            """
        )

        position_columns = {
            row["name"] for row in db.execute("PRAGMA table_info(kitt_demo_positions)").fetchall()
        }
        if "quantity_unit" not in position_columns:
            db.execute("ALTER TABLE kitt_demo_positions ADD COLUMN quantity_unit TEXT NOT NULL DEFAULT 'UNITS'")
        if "contract_size" not in position_columns:
            db.execute("ALTER TABLE kitt_demo_positions ADD COLUMN contract_size REAL NOT NULL DEFAULT 1.0")
        if "contract_size_source" not in position_columns:
            db.execute("ALTER TABLE kitt_demo_positions ADD COLUMN contract_size_source TEXT NOT NULL DEFAULT 'UNIT_QUANTITY'")

        db.execute(
            """
            CREATE TABLE IF NOT EXISTS kitt_demo_ledger (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                amount REAL NOT NULL,
                balance_after REAL NOT NULL,
                reference_id TEXT,
                description TEXT NOT NULL,
                metadata TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY(account_id)
                    REFERENCES kitt_demo_accounts(id)
            )
            """
        )

        db.execute("""
            CREATE TABLE IF NOT EXISTS kitt_quick_demo_positions (
                session_id TEXT NOT NULL,
                position_id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL,
                setup_id TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY(position_id) REFERENCES kitt_demo_positions(id),
                FOREIGN KEY(account_id) REFERENCES kitt_demo_accounts(id)
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_quick_demo_positions_session
            ON kitt_quick_demo_positions(session_id, created_at)
        """)
        db.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_quick_demo_setup_session
            ON kitt_quick_demo_positions(session_id, setup_id)
            WHERE setup_id IS NOT NULL
        """)

        db.execute(
            """
            CREATE INDEX IF NOT EXISTS
            idx_demo_positions_account_status
            ON kitt_demo_positions(account_id, status)
            """
        )

        db.execute(
            """
            CREATE INDEX IF NOT EXISTS
            idx_demo_ledger_account_created
            ON kitt_demo_ledger(account_id, created_at)
            """
        )

        db.commit()


def account_dict(row):
    return dict(row) if row else None


def get_account(account_id: str | None = None):
    initialise_demo_schema()

    with connect() as db:
        if account_id:
            row = db.execute(
                """
                SELECT * FROM kitt_demo_accounts
                WHERE id = ?
                """,
                (account_id,),
            ).fetchone()
        else:
            row = db.execute(
                """
                SELECT * FROM kitt_demo_accounts
                WHERE enabled = 1
                ORDER BY created_at DESC
                LIMIT 1
                """
            ).fetchone()

    return account_dict(row)


def create_demo_account(
    name: str,
    starting_balance: float,
    currency: str = "USD",
    leverage_ceiling: int = 1000,
    max_position_risk_percent: float = DEFAULT_MAX_POSITION_RISK_PERCENT,
    max_drawdown_percent: float = DEFAULT_MAX_DRAWDOWN_PERCENT,
):
    initialise_demo_schema()

    if not name or len(name.strip()) < 2:
        raise ValueError("Account name is too short.")

    if starting_balance <= 0:
        raise ValueError("Starting balance must be positive.")

    currency = currency.upper()

    if currency not in SUPPORTED_CURRENCIES:
        raise ValueError("Unsupported account currency.")

    if isinstance(leverage_ceiling, bool) or not isinstance(leverage_ceiling, int) or not 1 <= leverage_ceiling <= 1000:
        raise ValueError(
            "Simulated leverage ceiling must be an integer between 1 and 1000."
        )

    if not math.isfinite(float(max_position_risk_percent)) or not 0.1 <= max_position_risk_percent <= 0.25:
        raise ValueError(
            "Simulated position risk limit must be between 0.1% and 0.25%."
        )

    if not 1 <= max_drawdown_percent <= 10:
        raise ValueError(
            "Simulated drawdown limit must be between 1% and 10%."
        )

    account_id = str(uuid.uuid4())
    timestamp = now_iso()

    with connect() as db:
        existing = db.execute(
            """
            SELECT id FROM kitt_demo_accounts
            WHERE enabled = 1
            """
        ).fetchone()

        if existing:
            raise ValueError(
                "An active demo account already exists. "
                "Disable it before creating another."
            )

        db.execute(
            """
            INSERT INTO kitt_demo_accounts (
                id, name, currency, starting_balance,
                balance, equity, peak_equity, leverage_ceiling,
                max_position_risk_percent,
                max_drawdown_percent, enabled,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                account_id,
                name.strip(),
                currency,
                starting_balance,
                starting_balance,
                starting_balance,
                starting_balance,
                leverage_ceiling,
                max_position_risk_percent,
                max_drawdown_percent,
                timestamp,
                timestamp,
            ),
        )

        db.execute(
            """
            INSERT INTO kitt_demo_ledger (
                account_id, event_type, amount,
                balance_after, description,
                metadata, created_at
            )
            VALUES (?, 'ACCOUNT_CREATED', ?, ?, ?, ?, ?)
            """,
            (
                account_id,
                starting_balance,
                starting_balance,
                "Virtual demo account initial funding.",
                json.dumps({"currency": currency}),
                timestamp,
            ),
        )

        db.commit()

    return get_account(account_id)


def list_demo_positions(
    account_id: str,
    status: str = "OPEN",
):
    initialise_demo_schema()

    with connect() as db:
        rows = db.execute(
            """
            SELECT * FROM kitt_demo_positions
            WHERE account_id = ? AND status = ?
            ORDER BY opened_at DESC
            """,
            (account_id, status.upper()),
        ).fetchall()

    return [dict(row) for row in rows]


def calculate_position_pnl(
    direction: str,
    quantity: float,
    entry_price: float,
    current_price: float,
    *,
    quantity_unit: str = "UNITS",
    contract_size: float = 1.0,
) -> float:
    unit = str(quantity_unit or "").upper()
    if unit not in {"LOTS", "UNITS"}:
        raise ValueError("Quantity unit must be LOTS or UNITS.")
    multiplier = float(contract_size) if unit == "LOTS" else 1.0
    if not math.isfinite(multiplier) or multiplier <= 0:
        raise ValueError("Contract size must be a positive finite number.")
    effective_quantity = float(quantity) * multiplier
    if direction == "BUY":
        return (current_price - entry_price) * effective_quantity

    if direction == "SELL":
        return (entry_price - current_price) * effective_quantity

    raise ValueError("Direction must be BUY or SELL.")


def account_metrics(account_id: str, *, connection=None):
    """Return account risk metrics, optionally inside an existing write transaction."""
    if connection is None:
        initialise_demo_schema()
        with connect() as db:
            return _account_metrics_from_connection(account_id, db)
    return _account_metrics_from_connection(account_id, connection)


def _account_metrics_from_connection(account_id: str, db):
    day_start = datetime.now(timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0
    ).isoformat()
    account = db.execute(
        "SELECT * FROM kitt_demo_accounts WHERE id = ?",
        (account_id,),
    ).fetchone()
    if not account:
        raise ValueError("Demo account not found.")
    positions = db.execute(
        "SELECT * FROM kitt_demo_positions WHERE account_id = ? AND status = 'OPEN'",
        (account_id,),
    ).fetchall()
    daily_realised_row = db.execute(
        """
        SELECT COALESCE(SUM(amount), 0) AS pnl
        FROM kitt_demo_ledger
        WHERE account_id = ? AND event_type = 'POSITION_CLOSED'
          AND created_at >= ?
        """,
        (account_id, day_start),
    ).fetchone()

    open_positions = [dict(row) for row in positions]
    balance = float(account["balance"])
    unrealised = sum(float(position["unrealised_pnl"]) for position in open_positions)
    used_margin = sum(float(position["margin_used"]) for position in open_positions)
    equity = balance + unrealised
    free_margin = equity - used_margin
    peak_equity = max(
        float(account["peak_equity"] or 0),
        float(account["starting_balance"]),
        equity,
    )
    drawdown_percent = (
        max(0.0, (peak_equity - equity) / peak_equity * 100.0)
        if peak_equity > 0 else 100.0
    )
    daily_realised_pnl = float(daily_realised_row["pnl"] or 0.0)
    daily_net_pnl = daily_realised_pnl + unrealised
    risk_unit_cash = equity * float(account["max_position_risk_percent"]) / 100.0
    daily_loss_r = (
        max(0.0, -daily_net_pnl) / risk_unit_cash
        if risk_unit_cash > 0 else float("inf")
    )

    open_stop_risk_cash = 0.0
    open_risk_data_valid = True
    for position in open_positions:
        try:
            entry = float(position["entry_price"])
            stop = float(position["stop_loss"])
            quantity = float(position["quantity"])
            contract_size = (
                float(position.get("contract_size") or 1.0)
                if str(position.get("quantity_unit") or "UNITS").upper() == "LOTS"
                else 1.0
            )
            direction = str(position["direction"]).upper()
            values = (entry, stop, quantity, contract_size)
            if (direction not in {"BUY", "SELL"}
                    or not all(math.isfinite(value) and value > 0 for value in values)):
                raise ValueError("Invalid open-position stop-risk data.")
            adverse_distance = entry - stop if direction == "BUY" else stop - entry
            open_stop_risk_cash += max(0.0, adverse_distance) * quantity * contract_size
        except (KeyError, TypeError, ValueError, OverflowError):
            open_risk_data_valid = False
            break
    if not math.isfinite(open_stop_risk_cash):
        open_risk_data_valid = False
    open_risk_r = (
        open_stop_risk_cash / risk_unit_cash
        if open_risk_data_valid and risk_unit_cash > 0 else None
    )

    db.execute(
        "UPDATE kitt_demo_accounts SET peak_equity = MAX(peak_equity, ?) WHERE id = ?",
        (peak_equity, account_id),
    )
    return {
        "account_id": account_id,
        "currency": account["currency"],
        "balance": round(balance, 2),
        "equity": round(equity, 2),
        "unrealised_pnl": round(unrealised, 2),
        "peak_equity": round(peak_equity, 2),
        "drawdown_percent": round(drawdown_percent, 4),
        "daily_realised_pnl": round(daily_realised_pnl, 2),
        "daily_net_pnl": round(daily_net_pnl, 2),
        "daily_loss_r": round(daily_loss_r, 4) if math.isfinite(daily_loss_r) else None,
        "daily_loss_limit_r": DEMO_MAX_DAILY_LOSS_R,
        "open_stop_risk_cash": round(open_stop_risk_cash, 4) if open_risk_data_valid else None,
        "open_risk_r": round(open_risk_r, 4) if open_risk_r is not None else None,
        "open_risk_data_valid": open_risk_data_valid,
        "open_risk_limit_r": DEMO_MAX_OPEN_RISK_R,
        "used_margin": round(used_margin, 2),
        "free_margin": round(free_margin, 2),
        "open_positions": len(open_positions),
        "leverage_ceiling": account["leverage_ceiling"],
        "max_position_risk_percent": account["max_position_risk_percent"],
        "max_drawdown_percent": account["max_drawdown_percent"],
    }

def open_simulated_position(
    account_id: str,
    symbol: str,
    direction: str,
    quantity: float,
    entry_price: float,
    leverage: int,
    stop_loss: float | None = None,
    target_price: float | None = None,
    max_open_positions: int | None = None,
    quick_session_id: str | None = None,
    setup_id: str | None = None,
    quantity_unit: str = "UNITS",
):
    initialise_demo_schema()

    symbol = symbol.upper()
    direction = direction.upper()

    if symbol not in SUPPORTED_SYMBOLS:
        raise ValueError("Unsupported instrument.")

    if direction not in {"BUY", "SELL"}:
        raise ValueError("Direction must be BUY or SELL.")

    if quantity <= 0 or entry_price <= 0:
        raise ValueError("Quantity and entry price must be positive.")
    quantity_unit = str(quantity_unit or "").strip().upper()
    if quantity_unit not in {"LOTS", "UNITS"}:
        raise ValueError("Quantity unit must be LOTS or UNITS.")
    if quantity_unit == "LOTS":
        contract_size, contract_size_source = resolve_demo_contract_size(symbol)
    else:
        contract_size, contract_size_source = 1.0, "UNIT_QUANTITY"
    effective_quantity = float(quantity) * contract_size

    if isinstance(leverage, bool) or not isinstance(leverage, int) or not 1 <= leverage <= 1000:
        raise ValueError("Leverage must be an integer between 1 and 1000.")
    if quick_session_id is not None and (
        not isinstance(quick_session_id, str) or not quick_session_id.strip()
    ):
        raise ValueError("A valid Quick Trading session ID is required.")
    if setup_id is not None and (
        not isinstance(setup_id, str) or not setup_id.strip() or len(setup_id) > 128
    ):
        raise ValueError("A valid research setup ID is required for session ownership.")

    account = get_account(account_id)

    if not account or not account["enabled"]:
        raise ValueError("Active demo account not found.")

    if leverage > account["leverage_ceiling"]:
        raise ValueError(
            "Requested simulated leverage exceeds the account ceiling."
        )

    if stop_loss is not None:
        if direction == "BUY" and stop_loss >= entry_price:
            raise ValueError("BUY stop reference must be below entry.")

        if direction == "SELL" and stop_loss <= entry_price:
            raise ValueError("SELL stop reference must be above entry.")

    if target_price is not None:
        if direction == "BUY" and target_price <= entry_price:
            raise ValueError("BUY target must be above entry.")

        if direction == "SELL" and target_price >= entry_price:
            raise ValueError("SELL target must be below entry.")

    notional = effective_quantity * entry_price
    margin_required = notional / leverage

    if stop_loss is None:
        raise ValueError(
            "A stop reference is required for simulated risk validation."
        )

    hypothetical_loss = abs(
        entry_price - stop_loss
    ) * effective_quantity

    metrics = account_metrics(account_id)

    if metrics["drawdown_percent"] >= float(account["max_drawdown_percent"]):
        raise ValueError(
            "Simulation halted: the configured maximum-equity-drawdown limit has been reached."
        )
    if metrics["daily_loss_r"] is None or metrics["daily_loss_r"] >= DEMO_MAX_DAILY_LOSS_R:
        raise ValueError(
            "Simulation halted: the daily loss limit of 3R has been reached."
        )
    if not metrics["open_risk_data_valid"] or metrics["open_risk_r"] is None:
        raise ValueError(
            "Simulation halted: existing open-position stop-risk data is incomplete."
        )
    if metrics["open_risk_r"] + (hypothetical_loss / max(
        metrics["equity"] * float(account["max_position_risk_percent"]) / 100,
        1e-12,
    )) > DEMO_MAX_OPEN_RISK_R + 1e-9:
        raise ValueError(
            "Simulation rejected: aggregate open stop exposure would exceed the 2R limit."
        )

    risk_cap = (
        metrics["equity"]
        * float(account["max_position_risk_percent"])
        / 100
    )

    if hypothetical_loss > risk_cap + max(1e-8, risk_cap * 1e-9):
        raise ValueError(
            "Simulation rejected: hypothetical stop exposure "
            "exceeds the account's configured risk limit."
        )

    if margin_required > metrics["free_margin"]:
        raise ValueError(
            "Simulation rejected: insufficient virtual free margin."
        )

    if max_open_positions is not None:
        if isinstance(max_open_positions, bool) or not isinstance(max_open_positions, int) or max_open_positions < 1:
            raise ValueError("Maximum open positions must be a positive integer.")

    position_id = str(uuid.uuid4())
    timestamp = now_iso()

    with connect() as db:
        # Serialize every account-level risk check with the insert. Without
        # this in-transaction recheck, concurrent candidates could each pass
        # against the same stale open-risk snapshot and collectively exceed 2R.
        db.execute("BEGIN IMMEDIATE")
        locked_metrics = account_metrics(account_id, connection=db)
        if locked_metrics["drawdown_percent"] >= float(account["max_drawdown_percent"]):
            raise ValueError("Simulation halted: the configured maximum-equity-drawdown limit has been reached.")
        if locked_metrics["daily_loss_r"] is None or locked_metrics["daily_loss_r"] >= DEMO_MAX_DAILY_LOSS_R:
            raise ValueError("Simulation halted: the daily loss limit of 3R has been reached.")
        if not locked_metrics["open_risk_data_valid"] or locked_metrics["open_risk_r"] is None:
            raise ValueError("Simulation halted: existing open-position stop-risk data is incomplete.")
        locked_risk_unit = locked_metrics["equity"] * float(account["max_position_risk_percent"]) / 100.0
        if locked_risk_unit <= 0 or locked_metrics["open_risk_r"] + hypothetical_loss / locked_risk_unit > DEMO_MAX_OPEN_RISK_R + 1e-9:
            raise ValueError("Simulation rejected: aggregate open stop exposure would exceed the 2R limit.")
        locked_risk_cap = locked_risk_unit
        if hypothetical_loss > locked_risk_cap + max(1e-8, locked_risk_cap * 1e-9):
            raise ValueError("Simulation rejected: hypothetical stop exposure exceeds the account's configured risk limit.")
        if margin_required > locked_metrics["free_margin"]:
            raise ValueError("Simulation rejected: insufficient virtual free margin.")
        if quick_session_id is not None:
            session = db.execute(
                """SELECT account_id, status, execution_mode, deadline_at
                   FROM quick_trading_sessions WHERE id = ?""",
                (quick_session_id,),
            ).fetchone()
            if session is None:
                raise ValueError("Quick Trading session was not found.")
            if session["status"] != "RUNNING" or session["execution_mode"] != "VIRTUAL_DEMO":
                raise ValueError("Virtual Demo positions can only be opened for a RUNNING VIRTUAL_DEMO session.")
            try:
                deadline = datetime.fromisoformat(
                    str(session["deadline_at"]).replace("Z", "+00:00")
                )
            except (TypeError, ValueError):
                raise ValueError("Quick Trading session deadline is invalid.")
            if deadline.tzinfo is None:
                raise ValueError("Quick Trading session deadline must include a timezone.")
            if datetime.now(timezone.utc) >= deadline.astimezone(timezone.utc):
                raise ValueError("Quick Trading session deadline has passed; no new virtual positions may open.")
            if session["account_id"] != account_id:
                raise ValueError("Quick Trading session and virtual demo account do not match.")
        if max_open_positions is not None:
            open_count = db.execute(
                """
                SELECT COUNT(*) AS total
                FROM kitt_demo_positions
                WHERE account_id = ? AND status = 'OPEN'
                """,
                (account_id,),
            ).fetchone()["total"]
            if int(open_count) >= max_open_positions:
                raise ValueError(
                    "Simulation rejected: the account's concurrent-position limit has been reached."
                )

        db.execute(
            """
            INSERT INTO kitt_demo_positions (
                id, account_id, symbol, direction,
                quantity, quantity_unit, contract_size, contract_size_source,
                entry_price, current_price, stop_loss, target_price, leverage,
                margin_used, unrealised_pnl, status, opened_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'OPEN', ?)
            """,
            (
                position_id,
                account_id,
                symbol,
                direction,
                quantity,
                quantity_unit,
                contract_size,
                contract_size_source,
                entry_price,
                entry_price,
                stop_loss,
                target_price,
                leverage,
                margin_required,
                timestamp,
            ),
        )

        if quick_session_id is not None:
            db.execute(
                """INSERT INTO kitt_quick_demo_positions (
                    session_id, position_id, account_id, setup_id, created_at
                ) VALUES (?, ?, ?, ?, ?)""",
                (quick_session_id, position_id, account_id, setup_id, timestamp),
            )

        db.execute(
            """
            INSERT INTO kitt_demo_ledger (
                account_id, event_type, amount,
                balance_after, reference_id,
                description, metadata, created_at
            )
            VALUES (?, 'POSITION_OPENED', 0, ?, ?, ?, ?, ?)
            """,
            (
                account_id,
                metrics["balance"],
                position_id,
                "Virtual position opened in simulation.",
                json.dumps({
                    "symbol": symbol,
                    "direction": direction,
                    "quantity": quantity,
                    "entry_price": entry_price,
                    "leverage": leverage,
                    "margin": margin_required,
                }),
                timestamp,
            ),
        )

        db.commit()

    return {
        "status": "simulated",
        "position_id": position_id,
        "position": {
            "symbol": symbol,
            "direction": direction,
            "quantity": quantity,
            "entry_price": entry_price,
            "stop_loss": stop_loss,
            "target_price": target_price,
            "leverage": leverage,
            "margin_used": round(margin_required, 2),
        },
    }


def mark_simulated_position(
    position_id: str,
    current_price: float,
):
    if current_price <= 0:
        raise ValueError("Current price must be positive.")

    timestamp = now_iso()

    with connect() as db:
        position = db.execute(
            """
            SELECT * FROM kitt_demo_positions
            WHERE id = ? AND status = 'OPEN'
            """,
            (position_id,),
        ).fetchone()

        if not position:
            raise ValueError("Open simulated position not found.")

        position = dict(position)

        pnl = calculate_position_pnl(
            position["direction"],
            float(position["quantity"]),
            float(position["entry_price"]),
            current_price,
            quantity_unit=position.get("quantity_unit", "UNITS"),
            contract_size=float(position.get("contract_size") or 1.0),
        )

        db.execute(
            """
            UPDATE kitt_demo_positions
            SET current_price = ?, unrealised_pnl = ?
            WHERE id = ?
            """,
            (
                current_price,
                pnl,
                position_id,
            ),
        )

        db.execute(
            """
            UPDATE kitt_demo_accounts
            SET equity = balance + (
                SELECT COALESCE(SUM(unrealised_pnl), 0)
                FROM kitt_demo_positions
                WHERE account_id = ? AND status = 'OPEN'
            ),
            peak_equity = MAX(peak_equity, balance + (
                SELECT COALESCE(SUM(unrealised_pnl), 0)
                FROM kitt_demo_positions
                WHERE account_id = ? AND status = 'OPEN'
            )),
            updated_at = ?
            WHERE id = ?
            """,
            (
                position["account_id"],
                position["account_id"],
                timestamp,
                position["account_id"],
            ),
        )

        db.commit()

    return {
        "position_id": position_id,
        "current_price": current_price,
        "unrealised_pnl": round(pnl, 2),
        "updated_at": timestamp,
    }


def close_simulated_position(
    position_id: str,
    close_price: float,
    reason: str = "MANUAL_SIMULATION_CLOSE",
):
    if close_price <= 0:
        raise ValueError("Close price must be positive.")

    timestamp = now_iso()

    with connect() as db:
        # Serialize close + ledger writes so concurrent monitor cycles cannot
        # realise the same virtual position twice.
        db.execute("BEGIN IMMEDIATE")
        position = db.execute(
            """
            SELECT * FROM kitt_demo_positions
            WHERE id = ? AND status = 'OPEN'
            """,
            (position_id,),
        ).fetchone()

        if not position:
            raise ValueError("Open simulated position not found.")

        position = dict(position)

        pnl = calculate_position_pnl(
            position["direction"],
            float(position["quantity"]),
            float(position["entry_price"]),
            close_price,
            quantity_unit=position.get("quantity_unit", "UNITS"),
            contract_size=float(position.get("contract_size") or 1.0),
        )

        account = db.execute(
            """
            SELECT * FROM kitt_demo_accounts
            WHERE id = ?
            """,
            (position["account_id"],),
        ).fetchone()

        if not account:
            raise ValueError("Demo account not found.")

        new_balance = float(account["balance"]) + pnl

        db.execute(
            """
            UPDATE kitt_demo_positions
            SET current_price = ?,
                unrealised_pnl = 0,
                status = 'CLOSED',
                closed_at = ?,
                close_price = ?,
                realised_pnl = ?
            WHERE id = ?
            """,
            (
                close_price,
                timestamp,
                close_price,
                pnl,
                position_id,
            ),
        )

        remaining_unrealised = db.execute(
            """
            SELECT COALESCE(SUM(unrealised_pnl), 0) AS total
            FROM kitt_demo_positions
            WHERE account_id = ? AND status = 'OPEN'
            """,
            (position["account_id"],),
        ).fetchone()["total"]
        new_equity = new_balance + float(remaining_unrealised or 0)

        db.execute(
            """
            UPDATE kitt_demo_accounts
            SET balance = ?,
                equity = ?,
                peak_equity = MAX(peak_equity, ?),
                updated_at = ?
            WHERE id = ?
            """,
            (
                new_balance,
                new_equity,
                new_equity,
                timestamp,
                position["account_id"],
            ),
        )

        db.execute(
            """
            INSERT INTO kitt_demo_ledger (
                account_id, event_type, amount,
                balance_after, reference_id,
                description, metadata, created_at
            )
            VALUES (?, 'POSITION_CLOSED', ?, ?, ?, ?, ?, ?)
            """,
            (
                position["account_id"],
                pnl,
                new_balance,
                position_id,
                reason,
                json.dumps({
                    "close_price": close_price,
                    "symbol": position["symbol"],
                    "direction": position["direction"],
                }),
                timestamp,
            ),
        )

        db.commit()

    # Learning ingestion happens after the position and ledger transaction commits.
    # A learning-store outage must never roll back or misreport a completed DEMO close.
    try:
        from app.services.learning import record_demo_learning_observation

        learning_sync = record_demo_learning_observation(position_id)
    except Exception as exc:
        learning_sync = {
            "status": "pending_sync",
            "error": str(exc)[:200],
            "recovery": "Use the idempotent DEMO learning sync endpoint to retry.",
        }

    return {
        "status": "closed",
        "position_id": position_id,
        "realised_pnl": round(pnl, 2),
        "new_balance": round(new_balance, 2),
        "new_equity": round(new_equity, 2),
        "closed_at": timestamp,
        "learning_sync": learning_sync,
    }


def account_history(
    account_id: str,
    limit: int = 100,
):
    initialise_demo_schema()

    with connect() as db:
        rows = db.execute(
            """
            SELECT * FROM kitt_demo_ledger
            WHERE account_id = ?
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (
                account_id,
                min(max(limit, 1), 500),
            ),
        ).fetchall()

    result = []

    for row in rows:
        item = dict(row)

        try:
            item["metadata"] = json.loads(
                item.get("metadata") or "{}"
            )
        except json.JSONDecodeError:
            item["metadata"] = {}

        result.append(item)

    return result

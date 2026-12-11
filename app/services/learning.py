import json
from datetime import datetime, timezone

from app.db.database import get_connection


LEARNING_SCHEMA_VERSION = "1.0.0"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def initialize_learning_schema() -> None:
    with get_connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS execution_learning_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trade_id INTEGER NOT NULL UNIQUE,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                side TEXT NOT NULL,
                strategy_version TEXT,
                exit_reason TEXT NOT NULL,
                outcome TEXT NOT NULL,
                net_pnl REAL NOT NULL,
                feature_snapshot TEXT NOT NULL,
                observation_tags TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (trade_id)
                    REFERENCES execution_trades(id)
                    ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_learning_symbol_timeframe
            ON execution_learning_records(symbol, timeframe);

            CREATE INDEX IF NOT EXISTS idx_learning_outcome
            ON execution_learning_records(outcome);

            CREATE INDEX IF NOT EXISTS idx_learning_exit_reason
            ON execution_learning_records(exit_reason);

            CREATE TABLE IF NOT EXISTS demo_learning_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                demo_position_id TEXT NOT NULL UNIQUE,
                account_id TEXT NOT NULL,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                side TEXT NOT NULL,
                strategy_version TEXT NOT NULL,
                exit_reason TEXT NOT NULL,
                outcome TEXT NOT NULL,
                net_pnl REAL NOT NULL,
                feature_snapshot TEXT NOT NULL,
                observation_tags TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_demo_learning_symbol_timeframe
            ON demo_learning_records(symbol, timeframe);

            CREATE INDEX IF NOT EXISTS idx_demo_learning_outcome
            ON demo_learning_records(outcome);
            """
        )


def record_learning_observation(trade_id: int) -> dict:
    initialize_learning_schema()

    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT
                t.id AS trade_id,
                t.entry_price,
                t.exit_price,
                t.gross_pnl,
                t.costs,
                t.net_pnl,
                t.exit_reason,
                t.opened_at,
                t.closed_at,
                p.quantity,
                p.stop_loss,
                p.take_profit,
                o.symbol,
                o.timeframe,
                o.side,
                o.source
            FROM execution_trades t
            JOIN execution_positions p ON p.id = t.position_id
            JOIN execution_orders o ON o.id = p.order_id
            WHERE t.id = ?
            """,
            (trade_id,),
        ).fetchone()

        if row is None:
            raise ValueError(f"Trade {trade_id} was not found")

        trade = dict(row)
        net_pnl = float(trade["net_pnl"])

        if net_pnl > 0:
            outcome = "win"
        elif net_pnl < 0:
            outcome = "loss"
        else:
            outcome = "breakeven"

        exit_reason = str(trade["exit_reason"])
        tags = [f"exit:{exit_reason}", f"outcome:{outcome}"]

        if float(trade["costs"]) > 0:
            tags.append("transaction_costs_present")

        if exit_reason == "stop_loss":
            tags.append("protective_exit")
        elif exit_reason == "take_profit":
            tags.append("target_exit")
        else:
            tags.append("other_exit")

        features = {
            "symbol": trade["symbol"],
            "timeframe": trade["timeframe"],
            "side": trade["side"],
            "quantity": trade["quantity"],
            "entry_price": trade["entry_price"],
            "exit_price": trade["exit_price"],
            "stop_loss": trade["stop_loss"],
            "take_profit": trade["take_profit"],
            "gross_pnl": trade["gross_pnl"],
            "costs": trade["costs"],
            "net_pnl": trade["net_pnl"],
            "opened_at": trade["opened_at"],
            "closed_at": trade["closed_at"],
        }

        conn.execute(
            """
            INSERT INTO execution_learning_records (
                trade_id,
                symbol,
                timeframe,
                side,
                strategy_version,
                exit_reason,
                outcome,
                net_pnl,
                feature_snapshot,
                observation_tags,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trade_id) DO NOTHING
            """,
            (
                trade_id,
                trade["symbol"],
                trade["timeframe"],
                trade["side"],
                trade["source"] or "unknown",
                exit_reason,
                outcome,
                net_pnl,
                json.dumps(features, sort_keys=True),
                json.dumps(tags),
                _now(),
            ),
        )

        saved = conn.execute(
            """
            SELECT id
            FROM execution_learning_records
            WHERE trade_id = ?
            """,
            (trade_id,),
        ).fetchone()

    return {
        "status": "recorded",
        "learning_record_id": saved["id"] if saved else None,
        "trade_id": trade_id,
        "outcome": outcome,
        "tags": tags,
    }


def record_unobserved_trades(limit: int = 500) -> dict:
    initialize_learning_schema()

    if not 1 <= limit <= 2000:
        raise ValueError("limit must be between 1 and 2000")

    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT t.id
            FROM execution_trades t
            LEFT JOIN execution_learning_records l
                ON l.trade_id = t.id
            WHERE l.id IS NULL
            ORDER BY t.id ASC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    recorded = []
    errors = []

    for row in rows:
        trade_id = row["id"]
        try:
            recorded.append(record_learning_observation(trade_id))
        except Exception as exc:
            errors.append({
                "trade_id": trade_id,
                "error": str(exc),
            })

    return {
        "status": "completed",
        "checked": len(rows),
        "recorded": len(recorded),
        "errors": errors,
    }


def record_demo_learning_observation(position_id: str) -> dict:
    """Record one closed virtual DEMO position as an immutable learning observation."""
    initialize_learning_schema()
    if not isinstance(position_id, str) or not position_id.strip():
        raise ValueError("A valid DEMO position ID is required")

    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT
                p.id AS demo_position_id,
                p.account_id,
                p.symbol,
                p.direction,
                p.quantity,
                p.quantity_unit,
                p.contract_size,
                p.contract_size_source,
                p.entry_price,
                p.close_price,
                p.stop_loss,
                p.target_price,
                p.realised_pnl,
                p.opened_at,
                p.closed_at,
                COALESCE((
                    SELECT l.description
                    FROM kitt_demo_ledger l
                    WHERE l.reference_id = p.id
                      AND l.event_type = 'POSITION_CLOSED'
                    ORDER BY l.id DESC
                    LIMIT 1
                ), 'UNKNOWN') AS exit_reason
            FROM kitt_demo_positions p
            WHERE p.id = ? AND p.status = 'CLOSED'
              AND p.realised_pnl IS NOT NULL
            """,
            (position_id,),
        ).fetchone()
        if row is None:
            raise ValueError(
                f"Closed DEMO position {position_id} was not found"
            )

        position = dict(row)
        pnl = float(position["realised_pnl"])
        outcome = "win" if pnl > 0 else "loss" if pnl < 0 else "breakeven"
        exit_reason = str(position["exit_reason"])
        tags = [
            "source:internal_demo",
            f"exit:{exit_reason}",
            f"outcome:{outcome}",
        ]
        features = {
            "source": "internal_demo",
            "account_id": position["account_id"],
            "symbol": position["symbol"],
            "timeframe": "UNKNOWN",
            "side": position["direction"],
            "quantity": position["quantity"],
            "quantity_unit": position.get("quantity_unit", "UNITS"),
            "contract_size": float(position.get("contract_size") or 1.0),
            "contract_size_source": position.get("contract_size_source", "UNIT_QUANTITY"),
            "entry_price": position["entry_price"],
            "exit_price": position["close_price"],
            "stop_loss": position["stop_loss"],
            "target_price": position["target_price"],
            "net_pnl": pnl,
            "opened_at": position["opened_at"],
            "closed_at": position["closed_at"],
        }
        conn.execute(
            """
            INSERT INTO demo_learning_records (
                demo_position_id, account_id, symbol, timeframe, side,
                strategy_version, exit_reason, outcome, net_pnl,
                feature_snapshot, observation_tags, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(demo_position_id) DO NOTHING
            """,
            (
                position["demo_position_id"],
                position["account_id"],
                position["symbol"],
                "UNKNOWN",
                position["direction"],
                "demo_simulation_v1",
                exit_reason,
                outcome,
                pnl,
                json.dumps(features, sort_keys=True),
                json.dumps(tags),
                _now(),
            ),
        )
        saved = conn.execute(
            """
            SELECT id FROM demo_learning_records
            WHERE demo_position_id = ?
            """,
            (position_id,),
        ).fetchone()

    return {
        "status": "recorded",
        "source": "internal_demo",
        "learning_record_id": saved["id"] if saved else None,
        "demo_position_id": position_id,
        "outcome": outcome,
        "tags": tags,
    }


def record_unobserved_demo_positions(limit: int = 500) -> dict:
    """Idempotently ingest closed DEMO positions into the learning store."""
    initialize_learning_schema()
    if not 1 <= limit <= 2000:
        raise ValueError("limit must be between 1 and 2000")

    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT p.id
            FROM kitt_demo_positions p
            LEFT JOIN demo_learning_records l
                ON l.demo_position_id = p.id
            WHERE p.status = 'CLOSED'
              AND p.realised_pnl IS NOT NULL
              AND l.id IS NULL
            ORDER BY p.closed_at ASC, p.id ASC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    recorded = []
    errors = []
    for row in rows:
        try:
            recorded.append(record_demo_learning_observation(row["id"]))
        except Exception as exc:
            errors.append({"demo_position_id": row["id"], "error": str(exc)})

    return {
        "status": "completed",
        "source": "internal_demo",
        "checked": len(rows),
        "recorded": len(recorded),
        "errors": errors,
    }


def get_learning_summary(limit: int = 1000) -> dict:
    initialize_learning_schema()

    if not 1 <= limit <= 10000:
        raise ValueError("limit must be between 1 and 10000")

    with get_connection() as conn:
        totals = conn.execute(
            """
            SELECT
                COUNT(*) AS observations,
                SUM(CASE WHEN outcome = 'win' THEN 1 ELSE 0 END) AS wins,
                SUM(CASE WHEN outcome = 'loss' THEN 1 ELSE 0 END) AS losses,
                SUM(CASE WHEN outcome = 'breakeven' THEN 1 ELSE 0 END) AS breakeven,
                COALESCE(SUM(net_pnl), 0) AS total_net_pnl
            FROM (
                SELECT *
                FROM execution_learning_records
                ORDER BY id DESC
                LIMIT ?
            )
            """,
            (limit,),
        ).fetchone()

        by_market = conn.execute(
            """
            SELECT
                symbol,
                timeframe,
                side,
                COUNT(*) AS observations,
                SUM(CASE WHEN outcome = 'win' THEN 1 ELSE 0 END) AS wins,
                SUM(CASE WHEN outcome = 'loss' THEN 1 ELSE 0 END) AS losses,
                ROUND(AVG(net_pnl), 8) AS average_net_pnl,
                ROUND(SUM(net_pnl), 8) AS total_net_pnl
            FROM execution_learning_records
            GROUP BY symbol, timeframe, side
            ORDER BY observations DESC
            LIMIT 100
            """
        ).fetchall()

        by_exit_reason = conn.execute(
            """
            SELECT
                exit_reason,
                COUNT(*) AS observations,
                ROUND(AVG(net_pnl), 8) AS average_net_pnl,
                ROUND(SUM(net_pnl), 8) AS total_net_pnl
            FROM execution_learning_records
            GROUP BY exit_reason
            ORDER BY observations DESC
            """
        ).fetchall()

    total = dict(totals)

    with get_connection() as conn:
        demo_totals = conn.execute(
            """
            SELECT
                COUNT(*) AS observations,
                SUM(CASE WHEN outcome = 'win' THEN 1 ELSE 0 END) AS wins,
                SUM(CASE WHEN outcome = 'loss' THEN 1 ELSE 0 END) AS losses,
                SUM(CASE WHEN outcome = 'breakeven' THEN 1 ELSE 0 END) AS breakeven,
                COALESCE(SUM(net_pnl), 0) AS total_net_pnl
            FROM (
                SELECT * FROM demo_learning_records
                ORDER BY id DESC LIMIT ?
            )
            """,
            (limit,),
        ).fetchone()

    demo_total = dict(demo_totals)

    return {
        "status": "available",
        "schema_version": LEARNING_SCHEMA_VERSION,
        "observations": int(total["observations"] or 0),
        "wins": int(total["wins"] or 0),
        "losses": int(total["losses"] or 0),
        "breakeven": int(total["breakeven"] or 0),
        "total_net_pnl": float(total["total_net_pnl"] or 0),
        "by_market": [dict(row) for row in by_market],
        "by_exit_reason": [dict(row) for row in by_exit_reason],
        "adaptation_status": "observations_only",
        "demo_learning": {
            "observations": int(demo_total["observations"] or 0),
            "wins": int(demo_total["wins"] or 0),
            "losses": int(demo_total["losses"] or 0),
            "breakeven": int(demo_total["breakeven"] or 0),
            "total_net_pnl": float(demo_total["total_net_pnl"] or 0),
            "source": "internal_demo",
        },
        "total_observations_all_sources": (
            int(total["observations"] or 0)
            + int(demo_total["observations"] or 0)
        ),
    }
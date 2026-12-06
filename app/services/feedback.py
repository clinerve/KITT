import json
from datetime import datetime, timezone

from app.db.database import get_connection
from app.intelligence.feedback import (
    FEEDBACK_ENGINE_VERSION,
    analyse_learning_records,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def initialize_feedback_schema() -> None:
    with get_connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS strategy_feedback_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                engine_version TEXT NOT NULL,
                observations_used INTEGER NOT NULL,
                minimum_sample_size INTEGER NOT NULL,
                weak_segments INTEGER NOT NULL,
                report_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_feedback_reports_created
            ON strategy_feedback_reports(created_at);
            """
        )


def generate_strategy_feedback(
    limit: int = 5000,
    minimum_sample_size: int = 20,
) -> dict:
    initialize_feedback_schema()

    if not 1 <= limit <= 20000:
        raise ValueError("limit must be between 1 and 20000")

    if not 2 <= minimum_sample_size <= 1000:
        raise ValueError(
            "minimum_sample_size must be between 2 and 1000"
        )

    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT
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
            FROM execution_learning_records
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    records = [dict(row) for row in rows]

    report = analyse_learning_records(
        records=records,
        minimum_sample_size=minimum_sample_size,
    )

    report["observations_used"] = len(records)
    report["created_at"] = _now()

    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO strategy_feedback_reports (
                engine_version,
                observations_used,
                minimum_sample_size,
                weak_segments,
                report_json,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                FEEDBACK_ENGINE_VERSION,
                len(records),
                minimum_sample_size,
                report["weak_segments"],
                json.dumps(report, sort_keys=True),
                report["created_at"],
            ),
        )

        report_id = cursor.lastrowid

    report["report_id"] = report_id
    return report


def get_feedback_history(limit: int = 20) -> dict:
    initialize_feedback_schema()

    if not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200")

    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT
                id,
                engine_version,
                observations_used,
                minimum_sample_size,
                weak_segments,
                created_at
            FROM strategy_feedback_reports
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    return {
        "status": "available",
        "reports": [dict(row) for row in rows],
    }


def get_feedback_report(report_id: int) -> dict:
    initialize_feedback_schema()

    if report_id < 1:
        raise ValueError("report_id must be positive")

    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT id, report_json
            FROM strategy_feedback_reports
            WHERE id = ?
            """,
            (report_id,),
        ).fetchone()

    if row is None:
        raise ValueError(f"Feedback report {report_id} was not found")

    report = json.loads(row["report_json"])
    report["report_id"] = row["id"]
    return report
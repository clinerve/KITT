import json
from datetime import datetime, timezone

from app.db.database import get_connection
from app.intelligence.walk_forward import evaluate_walk_forward


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def initialize_walk_forward_schema() -> None:
    with get_connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS walk_forward_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                observations_used INTEGER NOT NULL,
                segments_tested INTEGER NOT NULL,
                segments_passed INTEGER NOT NULL,
                report_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_walk_forward_created
            ON walk_forward_reports(created_at);
            """
        )


def run_walk_forward_validation(
    limit: int = 10000,
    development_ratio: float = 0.70,
    minimum_observations: int = 20,
) -> dict:
    initialize_walk_forward_schema()

    if not 1 <= limit <= 20000:
        raise ValueError("limit must be between 1 and 20000")

    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT
                trade_id,
                symbol,
                timeframe,
                side,
                net_pnl,
                created_at
            FROM execution_learning_records
            ORDER BY created_at ASC, id ASC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    grouped = {}

    for raw in rows:
        record = dict(raw)
        key = (
            record["symbol"],
            record["timeframe"],
            record["side"],
        )
        grouped.setdefault(key, []).append(record)

    segment_reports = []

    for (symbol, timeframe, side), records in grouped.items():
        result = evaluate_walk_forward(
            records=records,
            development_ratio=development_ratio,
            minimum_observations=minimum_observations,
        )

        segment_reports.append({
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            **result,
        })

    passed = sum(
        1 for item in segment_reports
        if item.get("validation_passed")
    )

    report = {
        "status": "completed",
        "observations_used": len(rows),
        "segments_tested": len(segment_reports),
        "segments_passed": passed,
        "segments": segment_reports,
        "promotion_status": "manual_review_required",
        "created_at": _now(),
    }

    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO walk_forward_reports (
                observations_used,
                segments_tested,
                segments_passed,
                report_json,
                created_at
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                len(rows),
                len(segment_reports),
                passed,
                json.dumps(report, sort_keys=True),
                report["created_at"],
            ),
        )

        report["report_id"] = cursor.lastrowid

    return report


def get_walk_forward_history(limit: int = 20) -> dict:
    initialize_walk_forward_schema()

    if not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200")

    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT
                id,
                observations_used,
                segments_tested,
                segments_passed,
                created_at
            FROM walk_forward_reports
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    return {
        "status": "available",
        "reports": [dict(row) for row in rows],
    }


def get_walk_forward_report(report_id: int) -> dict:
    initialize_walk_forward_schema()

    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT id, report_json
            FROM walk_forward_reports
            WHERE id = ?
            """,
            (report_id,),
        ).fetchone()

    if row is None:
        raise ValueError(f"Walk-forward report {report_id} was not found")

    report = json.loads(row["report_json"])
    report["report_id"] = row["id"]
    return report
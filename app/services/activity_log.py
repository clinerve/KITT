
from __future__ import annotations

import json
import sqlite3

from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DATABASE_PATH = ROOT / "storage" / "kitt.db"

VALID_SEVERITIES = {
    "INFO",
    "WARNING",
    "ERROR",
    "SUCCESS",
}

VALID_CATEGORIES = {
    "SYSTEM",
    "MARKET",
    "RESEARCH",
    "SETUP",
    "DEMO",
    "RISK",
    "FEED",
    "LEARNING",
    "STRATEGY",
    "BACKTEST",
}


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def connect():
    DATABASE_PATH.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    db = sqlite3.connect(
        str(DATABASE_PATH),
        timeout=20,
    )

    db.row_factory = sqlite3.Row
    db.execute("PRAGMA busy_timeout=20000")

    return db


def initialise_activity_schema():
    with connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS kitt_activity_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL,
                event TEXT NOT NULL,
                severity TEXT NOT NULL,
                symbol TEXT,
                timeframe TEXT,
                reference_id TEXT,
                message TEXT NOT NULL,
                details TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

        db.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_kitt_activity_created
            ON kitt_activity_log(created_at)
        """)

        db.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_kitt_activity_category
            ON kitt_activity_log(category, severity)
        """)

        db.commit()


def record_activity(
    category: str,
    event: str,
    message: str,
    severity: str = "INFO",
    symbol: str | None = None,
    timeframe: str | None = None,
    reference_id: str | None = None,
    details: dict[str, Any] | None = None,
):
    if not category or not event or not message:
        raise ValueError(
            "Category, event and message are required."
        )

    category = category.strip().upper()
    severity = severity.strip().upper()

    if category not in VALID_CATEGORIES:
        category = "SYSTEM"

    if severity not in VALID_SEVERITIES:
        severity = "INFO"

    if details is not None and not isinstance(details, dict):
        raise ValueError("Activity details must be an object.")

    initialise_activity_schema()

    with connect() as db:
        cursor = db.execute("""
            INSERT INTO kitt_activity_log (
                category,
                event,
                severity,
                symbol,
                timeframe,
                reference_id,
                message,
                details,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            category,
            event.strip()[:80],
            severity,
            symbol.upper() if symbol else None,
            timeframe.upper() if timeframe else None,
            reference_id[:120] if reference_id else None,
            message.strip()[:500],
            json.dumps(
                details or {},
                default=str,
                sort_keys=True,
            ),
            now_iso(),
        ))

        return cursor.lastrowid


def get_activity(
    category: str | None = None,
    severity: str | None = None,
    limit: int = 100,
):
    initialise_activity_schema()

    conditions = []
    values = []

    if category:
        conditions.append("category = ?")
        values.append(category.strip().upper())

    if severity:
        severity = severity.strip().upper()

        if severity not in VALID_SEVERITIES:
            raise ValueError("Invalid activity severity.")

        conditions.append("severity = ?")
        values.append(severity)

    where = (
        "WHERE " + " AND ".join(conditions)
        if conditions else ""
    )

    limit = min(max(int(limit), 1), 500)
    values.append(limit)

    with connect() as db:
        rows = db.execute(f"""
            SELECT *
            FROM kitt_activity_log
            {where}
            ORDER BY id DESC
            LIMIT ?
        """, values).fetchall()

    result = []

    for row in rows:
        item = dict(row)

        try:
            item["details"] = json.loads(
                item["details"] or "{}"
            )
        except (json.JSONDecodeError, TypeError):
            item["details"] = {}

        result.append(item)

    return result


def activity_summary():
    initialise_activity_schema()

    with connect() as db:
        rows = db.execute("""
            SELECT severity, COUNT(*) AS total
            FROM kitt_activity_log
            GROUP BY severity
        """).fetchall()

        total = db.execute("""
            SELECT COUNT(*) AS total
            FROM kitt_activity_log
        """).fetchone()["total"]

    result = {
        severity.lower(): 0
        for severity in VALID_SEVERITIES
    }

    for row in rows:
        result[row["severity"].lower()] = row["total"]

    result["total"] = total

    return result

from __future__ import annotations

import sqlite3

from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DATABASE_PATH = ROOT / "storage" / "kitt.db"

SUPPORTED_SYMBOLS = {"EURUSD", "XAUUSD"}

SUPPORTED_TIMEFRAMES = {
    "M1", "M5", "M15", "M30",
    "H1", "H4", "D1", "W1",
}


def connect() -> sqlite3.Connection:
    DATABASE_PATH.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    connection = sqlite3.connect(
        str(DATABASE_PATH),
        timeout=20,
    )

    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout=20000")

    return connection


def _filters(
    symbol: str | None,
    timeframe: str | None,
    strategy_version: str | None,
    source: str | None = None,
) -> tuple[str, list[Any]]:
    conditions = []
    parameters: list[Any] = []

    if symbol:
        symbol = symbol.upper().strip()

        if symbol not in SUPPORTED_SYMBOLS:
            raise ValueError("Unsupported instrument.")

        conditions.append("symbol = ?")
        parameters.append(symbol)

    if timeframe:
        timeframe = timeframe.upper().strip()

        if timeframe not in SUPPORTED_TIMEFRAMES:
            raise ValueError("Unsupported timeframe.")

        conditions.append("timeframe = ?")
        parameters.append(timeframe)

    if strategy_version:
        conditions.append("strategy_version = ?")
        parameters.append(strategy_version.strip())

    if source:
        conditions.append("source = ?")
        parameters.append(source.strip())

    where = (
        "WHERE " + " AND ".join(conditions)
        if conditions
        else ""
    )

    return where, parameters


def setup_analytics(
    symbol: str | None = None,
    timeframe: str | None = None,
    strategy_version: str | None = None,
    source: str | None = None,
) -> dict[str, Any]:
    # Ensure the table exists even when analytics is the
    # first setup-related request after application startup.
    from app.services.setup_engine import (
        initialise_setup_schema,
        update_setup_lifecycle,
    )

    initialise_setup_schema()
    # Analytics must not expose legacy WAIT rows left by older versions.
    # Reuse the same expiry/cleanup path as the setup catalogue and summary.
    update_setup_lifecycle()

    where, parameters = _filters(
        symbol,
        timeframe,
        strategy_version,
        source,
    )

    with connect() as connection:
        total = connection.execute(
            f"""
            SELECT COUNT(*) AS total
            FROM kitt_research_setups
            {where}
            """,
            parameters,
        ).fetchone()["total"]

        statuses = connection.execute(
            f"""
            SELECT status, COUNT(*) AS total
            FROM kitt_research_setups
            {where}
            GROUP BY status
            ORDER BY status
            """,
            parameters,
        ).fetchall()

        instruments = connection.execute(
            f"""
            SELECT symbol, COUNT(*) AS total
            FROM kitt_research_setups
            {where}
            GROUP BY symbol
            ORDER BY symbol
            """,
            parameters,
        ).fetchall()

        timeframes = connection.execute(
            f"""
            SELECT timeframe, COUNT(*) AS total
            FROM kitt_research_setups
            {where}
            GROUP BY timeframe
            ORDER BY timeframe
            """,
            parameters,
        ).fetchall()

        versions = connection.execute(
            f"""
            SELECT strategy_name, strategy_version,
                   COUNT(*) AS total
            FROM kitt_research_setups
            {where}
            GROUP BY strategy_name, strategy_version
            ORDER BY strategy_name, strategy_version
            """,
            parameters,
        ).fetchall()

        score_bands = connection.execute(
            f"""
            SELECT
                CASE
                    WHEN score < 40 THEN '0-39'
                    WHEN score < 60 THEN '40-59'
                    WHEN score < 80 THEN '60-79'
                    ELSE '80-100'
                END AS score_band,
                COUNT(*) AS total
            FROM kitt_research_setups
            {where}
            GROUP BY score_band
            ORDER BY score_band
            """,
            parameters,
        ).fetchall()

        average_score = connection.execute(
            f"""
            SELECT AVG(score) AS average_score
            FROM kitt_research_setups
            {where}
            """,
            parameters,
        ).fetchone()["average_score"]

    return {
        "classification": "DESCRIPTIVE_RESEARCH_STATISTICS",
        "total_setups": total,
        "average_rule_score": (
            round(float(average_score), 2)
            if average_score is not None
            else None
        ),
        "by_status": {
            row["status"]: row["total"]
            for row in statuses
        },
        "by_symbol": {
            row["symbol"]: row["total"]
            for row in instruments
        },
        "by_timeframe": {
            row["timeframe"]: row["total"]
            for row in timeframes
        },
        "by_strategy_version": [
            {
                "strategy_name": row["strategy_name"],
                "strategy_version": row["strategy_version"],
                "setups": row["total"],
            }
            for row in versions
        ],
        "by_score_band": {
            row["score_band"]: row["total"]
            for row in score_bands
        },
        "interpretation": (
            "Setup scores measure rule alignment. "
            "They are not calibrated probabilities, "
            "win rates or expected returns."
        ),
    }
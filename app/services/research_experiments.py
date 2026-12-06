from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import sqlite3
from typing import Any

from app.db.database import get_connection
from app.services.research_dataset_lineage import validate_experiment_dataset_lineage
from app.services.research_audit import append_research_audit_event


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def _experiment_identity(report: dict) -> tuple[str, dict]:
    required = (
        "dataset_fingerprint", "strategy_version", "symbol", "timeframe",
        "evaluation_engine_version", "backtest_engine_version", "parameters",
        "split", "cost_assumptions",
    )
    missing = [key for key in required if key not in report]
    if missing:
        raise ValueError("Experiment report is missing identity fields: " + ", ".join(missing))
    lineage = validate_experiment_dataset_lineage(report)
    identity = {key: report[key] for key in required}
    provenance = report.get("dataset_provenance")
    if provenance is not None:
        if not isinstance(provenance, dict):
            raise ValueError("dataset_provenance must be an object.")
        provenance_fingerprint = provenance.get("provenance_fingerprint")
        if not isinstance(provenance_fingerprint, str) or len(provenance_fingerprint) != 64:
            raise ValueError("Dataset provenance fingerprint must be SHA-256.")
        identity["dataset_provenance_fingerprint"] = provenance_fingerprint
    if lineage["versioned"]:
        identity["dataset_version_id"] = lineage["dataset_version_id"]
        identity["snapshot_fingerprint"] = lineage["snapshot_fingerprint"]
        identity["dataset_provenance_fingerprint"] = lineage["provenance_fingerprint"]
    if len(str(identity["dataset_fingerprint"])) != 64:
        raise ValueError("Experiment dataset fingerprint must be SHA-256.")
    if identity["symbol"] not in {"EURUSD", "XAUUSD"}:
        raise ValueError("Unsupported experiment instrument.")
    if identity["timeframe"] not in {"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"}:
        raise ValueError("Unsupported experiment timeframe.")
    digest = sha256(_canonical(identity).encode("utf-8")).hexdigest()
    return digest, identity


def initialize_research_experiment_schema() -> None:
    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS research_experiments (
                experiment_id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                dataset_fingerprint TEXT NOT NULL,
                strategy_version TEXT NOT NULL,
                evaluation_engine_version TEXT NOT NULL,
                identity_json TEXT NOT NULL,
                report_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                report_sha256 TEXT,
                identity_sha256 TEXT
            )
        """)
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(research_experiments)").fetchall()}
        if "report_sha256" not in columns:
            connection.execute("ALTER TABLE research_experiments ADD COLUMN report_sha256 TEXT")
        if "identity_sha256" not in columns:
            connection.execute("ALTER TABLE research_experiments ADD COLUMN identity_sha256 TEXT")
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_research_experiments_market
            ON research_experiments(symbol, timeframe, created_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_research_experiments_dataset
            ON research_experiments(dataset_fingerprint)
        """)


def persist_research_experiment(report: dict) -> dict:
    if not isinstance(report, dict):
        raise ValueError("Experiment report must be an object.")
    experiment_id, identity = _experiment_identity(report)
    initialize_research_experiment_schema()
    now = datetime.now(timezone.utc).isoformat()
    stored_report = dict(report)
    stored_report["experiment_id"] = experiment_id
    stored_report["created_at"] = now
    report_json = _canonical(stored_report)
    report_hash = sha256(report_json.encode("utf-8")).hexdigest()
    identity_hash = sha256(_canonical(identity).encode("utf-8")).hexdigest()
    with get_connection() as connection:
        cursor = connection.execute("""
            INSERT OR IGNORE INTO research_experiments (
                experiment_id, symbol, timeframe, dataset_fingerprint,
                strategy_version, evaluation_engine_version, identity_json,
                report_json, created_at, report_sha256, identity_sha256
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            experiment_id, identity["symbol"], identity["timeframe"],
            identity["dataset_fingerprint"], str(identity["strategy_version"]),
            str(identity["evaluation_engine_version"]), _canonical(identity),
            report_json, now, report_hash, identity_hash,
        ))
        row = connection.execute(
            "SELECT report_json, report_sha256, identity_sha256 FROM research_experiments WHERE experiment_id = ?",
            (experiment_id,),
        ).fetchone()
    if row is None:
        raise sqlite3.DatabaseError("Experiment persistence failed.")
    saved = json.loads(row["report_json"])
    actual_hash = sha256(_canonical(saved).encode("utf-8")).hexdigest()
    if row["report_sha256"] and actual_hash != row["report_sha256"]:
        raise sqlite3.DatabaseError("Stored experiment report integrity verification failed.")
    if row["identity_sha256"] and row["identity_sha256"] != identity_hash:
        raise sqlite3.DatabaseError("Stored experiment identity integrity verification failed.")
    if cursor.rowcount == 1:
        append_research_audit_event("research_experiment", experiment_id, "created", {
            "report_sha256": report_hash,
            "identity_sha256": identity_hash,
            "dataset_version_id": identity.get("dataset_version_id"),
        })
    saved["integrity"] = {
        "status": "verified" if row["report_sha256"] else "legacy_unverified",
        "report_sha256": row["report_sha256"],
        "identity_sha256": row["identity_sha256"],
    }
    saved["persistence"] = {"persisted": True, "deduplicated": cursor.rowcount == 0}
    return saved


def list_research_experiments(
    symbol: str | None = None,
    timeframe: str | None = None,
    limit: int = 50,
) -> dict:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200.")
    clauses = []
    values: list[Any] = []
    if symbol:
        symbol = str(symbol).strip().upper()
        if symbol not in {"EURUSD", "XAUUSD"}:
            raise ValueError("Unsupported experiment instrument.")
        clauses.append("symbol = ?")
        values.append(symbol)
    if timeframe:
        timeframe = str(timeframe).strip().upper()
        if timeframe not in {"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"}:
            raise ValueError("Unsupported experiment timeframe.")
        clauses.append("timeframe = ?")
        values.append(timeframe)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    values.append(limit)
    initialize_research_experiment_schema()
    with get_connection() as connection:
        rows = connection.execute(f"""
            SELECT experiment_id, symbol, timeframe, dataset_fingerprint,
                   strategy_version, evaluation_engine_version, created_at
            FROM research_experiments {where}
            ORDER BY created_at DESC, experiment_id DESC LIMIT ?
        """, values).fetchall()
    return {"items": [dict(row) for row in rows], "count": len(rows)}


def get_research_experiment(experiment_id: str) -> dict | None:
    if not experiment_id or len(experiment_id) != 64:
        return None
    initialize_research_experiment_schema()
    with get_connection() as connection:
        row = connection.execute(
            "SELECT report_json, identity_json, report_sha256, identity_sha256 FROM research_experiments WHERE experiment_id = ?",
            (experiment_id,),
        ).fetchone()
    if row is None:
        return None
    try:
        report = json.loads(row["report_json"])
    except (TypeError, json.JSONDecodeError) as exc:
        raise sqlite3.DatabaseError("Stored experiment report is invalid.") from exc
    if not isinstance(report, dict):
        return None
    try:
        identity_digest, identity = _experiment_identity(report)
    except (TypeError, ValueError) as exc:
        raise sqlite3.DatabaseError(
            "Stored experiment identity integrity verification failed."
        ) from exc
    stored_identity = json.loads(row["identity_json"])
    identity_hash = sha256(_canonical(identity).encode("utf-8")).hexdigest()
    report_hash = sha256(_canonical(report).encode("utf-8")).hexdigest()
    if identity_digest != experiment_id or stored_identity != identity:
        raise sqlite3.DatabaseError("Stored experiment identity integrity verification failed.")
    if row["identity_sha256"] and row["identity_sha256"] != identity_hash:
        raise sqlite3.DatabaseError("Stored experiment identity hash verification failed.")
    if row["report_sha256"] and row["report_sha256"] != report_hash:
        raise sqlite3.DatabaseError("Stored experiment report integrity verification failed.")
    report["integrity"] = {
        "status": "verified" if row["report_sha256"] else "legacy_unverified",
        "report_sha256": row["report_sha256"],
        "identity_sha256": row["identity_sha256"],
    }
    return report

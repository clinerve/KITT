from __future__ import annotations

from datetime import datetime, timezone
import json
import sqlite3

from app.db.database import get_connection
from app.services.research_experiments import get_research_experiment
from app.services.research_dataset_lineage import validate_experiment_dataset_lineage

EVIDENCE_CLASSES = {"exploratory", "validation", "holdout"}


def initialize_evidence_governance_schema() -> None:
    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS research_evidence_governance (
                experiment_id TEXT PRIMARY KEY,
                evidence_classification TEXT NOT NULL,
                parent_experiment_id TEXT,
                holdout_final INTEGER NOT NULL DEFAULT 0,
                record_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_evidence_governance_parent
            ON research_evidence_governance(parent_experiment_id)
        """)


def classify_research_experiment(
    experiment_id: str,
    evidence_classification: str,
    parent_experiment_id: str | None = None,
) -> dict:
    classification = str(evidence_classification or "").strip().lower()
    if classification not in EVIDENCE_CLASSES:
        raise ValueError("Classification must be exploratory, validation or holdout.")
    experiment = get_research_experiment(experiment_id)
    if experiment is None:
        raise ValueError("Research experiment was not found.")

    parent = None
    if parent_experiment_id:
        if parent_experiment_id == experiment_id:
            raise ValueError("An experiment cannot be its own parent.")
        parent = get_research_experiment(parent_experiment_id)
        if parent is None:
            raise ValueError("Parent experiment was not found.")
        if (parent.get("symbol"), parent.get("timeframe")) != (
            experiment.get("symbol"), experiment.get("timeframe")
        ):
            raise ValueError("Parent and child must use the same symbol and timeframe.")

    holdout_final = classification == "holdout"
    if holdout_final and not isinstance(experiment.get("partitions", {}).get("test"), dict):
        raise ValueError("A final holdout classification requires a recorded test partition.")
    if holdout_final:
        lineage = validate_experiment_dataset_lineage(experiment)
        if not lineage.get("versioned") or lineage.get("status") != "verified":
            raise ValueError("A final holdout requires verified immutable dataset lineage.")
        integrity = experiment.get("integrity") or {}
        if integrity.get("status") != "verified":
            raise ValueError("A final holdout requires a verified persisted experiment report.")

    initialize_evidence_governance_schema()
    now = datetime.now(timezone.utc).isoformat()
    record = {
        "experiment_id": experiment_id,
        "evidence_classification": classification,
        "parent_experiment_id": parent_experiment_id,
        "holdout_final": holdout_final,
        "holdout_read_only": holdout_final,
        "strategy_optimisation_permitted_from_holdout": False,
        "created_at": now,
        "immutability": "append-only; classification and lineage cannot be overwritten",
    }
    with get_connection() as connection:
        existing = connection.execute(
            "SELECT record_json FROM research_evidence_governance WHERE experiment_id = ?",
            (experiment_id,),
        ).fetchone()
        if existing:
            saved = json.loads(existing["record_json"])
            if (
                saved.get("evidence_classification") == classification
                and saved.get("parent_experiment_id") == parent_experiment_id
            ):
                saved["idempotent"] = True
                return saved
            raise ValueError("Evidence governance is immutable once recorded.")
        connection.execute("""
            INSERT INTO research_evidence_governance
            (experiment_id, evidence_classification, parent_experiment_id,
             holdout_final, record_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            experiment_id, classification, parent_experiment_id,
            int(holdout_final), json.dumps(record, sort_keys=True), now,
        ))
    record["idempotent"] = False
    return record


def get_research_evidence_governance(experiment_id: str | None = None, limit: int = 100) -> dict:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200.")
    initialize_evidence_governance_schema()
    with get_connection() as connection:
        if experiment_id:
            rows = connection.execute("""
                SELECT record_json FROM research_evidence_governance
                WHERE experiment_id = ? ORDER BY created_at DESC LIMIT ?
            """, (experiment_id, limit)).fetchall()
        else:
            rows = connection.execute("""
                SELECT record_json FROM research_evidence_governance
                ORDER BY created_at DESC LIMIT ?
            """, (limit,)).fetchall()
    return {"items": [json.loads(row["record_json"]) for row in rows], "count": len(rows)}

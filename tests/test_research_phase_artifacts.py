import pytest

from app.db import database
from app.services import research_jobs, research_phase_artifacts as artifacts


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    path = tmp_path / "kitt-artifacts.db"
    monkeypatch.setattr(database, "DATABASE_PATH", path)
    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)
    research_jobs.initialize_research_jobs_schema()
    artifacts.initialize_phase_artifacts_schema()
    return path


def _claim():
    job = research_jobs.create_research_job("EURUSD", "H1", 300)
    claim = research_jobs.claim_research_job(job["job_id"], worker_id="worker-a")
    return job, claim


def test_phase_artifact_is_persisted_and_hash_verified(isolated_db):
    job, claim = _claim()
    saved = artifacts.save_research_phase_artifact(
        job["job_id"], claim["lease_token"], "market_data",
        {"candle_count": 300, "source": "verified_store"}, worker_id="worker-a",
    )
    listing = artifacts.list_research_phase_artifacts(job["job_id"], include_payload=True)
    assert saved["stored"] is True
    assert listing["items"][0]["verified"] is True
    assert listing["items"][0]["payload"]["candle_count"] == 300


def test_artifact_requires_current_worker_lease(isolated_db):
    job, claim = _claim()
    with pytest.raises(ValueError, match="lease"):
        artifacts.save_research_phase_artifact(
            job["job_id"], claim["lease_token"], "market_data", {},
            worker_id="worker-b",
        )


def test_artifact_cannot_be_written_after_lease_expiry(isolated_db):
    job, claim = _claim()
    with database.get_connection() as connection:
        connection.execute(
            "UPDATE research_jobs SET lease_expires_at = '2000-01-01T00:00:00+00:00' WHERE job_id = ?",
            (job["job_id"],),
        )
    with pytest.raises(ValueError, match="lease"):
        artifacts.save_research_phase_artifact(
            job["job_id"], claim["lease_token"], "market_data", {},
            worker_id="worker-a",
        )


def test_phase_artifact_is_immutable_per_attempt(isolated_db):
    job, claim = _claim()
    artifacts.save_research_phase_artifact(
        job["job_id"], claim["lease_token"], "market_data", {},
        worker_id="worker-a",
    )
    with pytest.raises(ValueError, match="immutable"):
        artifacts.save_research_phase_artifact(
            job["job_id"], claim["lease_token"], "market_data", {"changed": True},
            worker_id="worker-a",
        )


def test_artifact_rejects_oversized_payload(isolated_db):
    job, claim = _claim()
    with pytest.raises(ValueError, match="256 KB"):
        artifacts.save_research_phase_artifact(
            job["job_id"], claim["lease_token"], "market_data",
            {"large": "x" * (artifacts.MAX_ARTIFACT_BYTES + 1)},
            worker_id="worker-a",
        )


def test_artifact_rejects_incomplete_dependency_contract(isolated_db):
    job, claim = _claim()
    with pytest.raises(ValueError, match="dependency hashes"):
        artifacts.save_research_phase_artifact(
            job["job_id"], claim["lease_token"], "data_quality", {},
            worker_id="worker-a",
        )


def test_artifact_integrity_tampering_is_reported(isolated_db):
    job, claim = _claim()
    artifacts.save_research_phase_artifact(
        job["job_id"], claim["lease_token"], "market_data", {"candle_count": 10},
        worker_id="worker-a",
    )
    with database.get_connection() as connection:
        connection.execute(
            "UPDATE research_job_phase_artifacts SET payload_json = ? WHERE job_id = ?",
            ('{"candle_count":999}', job["job_id"]),
        )
    listing = artifacts.list_research_phase_artifacts(job["job_id"])
    assert listing["items"][0]["verified"] is False
    assert listing["items"][0]["verification_reason"] == "integrity_mismatch"


def test_artifact_fingerprint_detects_job_parameter_change(isolated_db):
    job, claim = _claim()
    artifacts.save_research_phase_artifact(
        job["job_id"], claim["lease_token"], "market_data", {},
        worker_id="worker-a",
    )
    with database.get_connection() as connection:
        connection.execute(
            "UPDATE research_jobs SET candle_limit = 301 WHERE job_id = ?",
            (job["job_id"],),
        )
    listing = artifacts.list_research_phase_artifacts(job["job_id"])
    assert listing["items"][0]["verification_reason"] == "job_parameters_mismatch"


def test_recovery_plan_requires_active_lease_for_reuse(isolated_db):
    job, claim = _claim()
    artifacts.save_research_phase_artifact(
        job["job_id"], claim["lease_token"], "market_data", {},
        worker_id="worker-a",
    )
    plan = artifacts.get_research_phase_recovery_plan(job["job_id"])
    assert plan["resume_enabled"] is False
    assert plan["phases"]["market_data"]["artifact_available"] is True
    assert plan["phases"]["market_data"]["reusable"] is False
    assert plan["phases"]["market_data"]["reason"] == "requires_active_lease_and_dependency_match"


def test_missing_job_returns_none(isolated_db):
    assert artifacts.list_research_phase_artifacts("missing") is None
    assert artifacts.get_research_phase_recovery_plan("missing") is None


def test_non_json_values_are_rejected(isolated_db):
    job, claim = _claim()
    with pytest.raises((TypeError, ValueError)):
        artifacts.save_research_phase_artifact(
            job["job_id"], claim["lease_token"], "market_data",
            {"invalid": float("nan")}, worker_id="worker-a",
        )



def test_dependent_artifact_requires_verified_upstream_hash(isolated_db):
    job, claim = _claim()
    upstream = artifacts.save_research_phase_artifact(
        job["job_id"], claim["lease_token"], "market_data", {"candles": 300},
        worker_id="worker-a",
    )
    with pytest.raises(ValueError, match="dependency hash mismatch"):
        artifacts.save_research_phase_artifact(
            job["job_id"], claim["lease_token"], "data_quality", {"valid": True},
            dependency_hashes={"market_data": "0" * 64}, worker_id="worker-a",
        )
    saved = artifacts.save_research_phase_artifact(
        job["job_id"], claim["lease_token"], "data_quality", {"valid": True},
        dependency_hashes={"market_data": upstream["payload_hash"]},
        worker_id="worker-a",
    )
    assert saved["stored"] is True


def test_dependent_artifact_rejects_missing_upstream(isolated_db):
    job, claim = _claim()
    with pytest.raises(ValueError, match="dependency artifact is missing"):
        artifacts.save_research_phase_artifact(
            job["job_id"], claim["lease_token"], "data_quality", {"valid": True},
            dependency_hashes={"market_data": "a" * 64}, worker_id="worker-a",
        )



def test_verified_prior_attempt_artifact_can_be_loaded(isolated_db):
    job, claim = _claim()
    saved = artifacts.save_research_phase_artifact(
        job["job_id"], claim["lease_token"], "market_data",
        {"candles": [{"close": 1.2}]}, worker_id="worker-a",
    )
    with database.get_connection() as connection:
        connection.execute(
            "UPDATE research_jobs SET attempts = 2 WHERE job_id = ?",
            (job["job_id"],),
        )
    loaded = artifacts.load_reusable_research_phase_artifact(
        job["job_id"], claim["lease_token"], "market_data", 2,
        dependency_hashes={}, worker_id="worker-a",
    )
    assert loaded["reusable"] is True
    assert loaded["payload_hash"] == saved["payload_hash"]
    assert loaded["payload"]["candles"][0]["close"] == 1.2


def test_reusable_artifact_requires_exact_dependency_hashes(isolated_db):
    job, claim = _claim()
    upstream = artifacts.save_research_phase_artifact(
        job["job_id"], claim["lease_token"], "market_data", {"candles": []},
        worker_id="worker-a",
    )
    artifacts.save_research_phase_artifact(
        job["job_id"], claim["lease_token"], "data_quality", {"status": "healthy"},
        dependency_hashes={"market_data": upstream["payload_hash"]},
        worker_id="worker-a",
    )
    with database.get_connection() as connection:
        connection.execute(
            "UPDATE research_jobs SET attempts = 2 WHERE job_id = ?",
            (job["job_id"],),
        )
    loaded = artifacts.load_reusable_research_phase_artifact(
        job["job_id"], claim["lease_token"], "data_quality", 2,
        dependency_hashes={"market_data": "f" * 64}, worker_id="worker-a",
    )
    assert loaded is None


def test_reusable_artifact_rejects_stale_lease_and_attempt(isolated_db):
    job, claim = _claim()
    artifacts.save_research_phase_artifact(
        job["job_id"], claim["lease_token"], "market_data", {},
        worker_id="worker-a",
    )
    with pytest.raises(ValueError, match="lease or attempt"):
        artifacts.load_reusable_research_phase_artifact(
            job["job_id"], "wrong-token", "market_data", 1,
            dependency_hashes={}, worker_id="worker-a",
        )


def test_reusable_artifact_skips_corrupted_prior_attempt(isolated_db):
    job, claim = _claim()
    artifacts.save_research_phase_artifact(
        job["job_id"], claim["lease_token"], "market_data", {"candles": []},
        worker_id="worker-a",
    )
    with database.get_connection() as connection:
        connection.execute(
            "UPDATE research_jobs SET attempts = 2 WHERE job_id = ?",
            (job["job_id"],),
        )
        connection.execute(
            "UPDATE research_job_phase_artifacts SET payload_json = ? WHERE job_id = ?",
            ('{"candles":[{"close":99}]}', job["job_id"]),
        )
    loaded = artifacts.load_reusable_research_phase_artifact(
        job["job_id"], claim["lease_token"], "market_data", 2,
        dependency_hashes={}, worker_id="worker-a",
    )
    assert loaded is None


def test_lineage_audit_accepts_valid_dependency_chain(isolated_db):
    job, claim = _claim()
    upstream = artifacts.save_research_phase_artifact(
        job["job_id"], claim["lease_token"], "market_data", {"candles": []},
        worker_id="worker-a",
    )
    downstream = artifacts.save_research_phase_artifact(
        job["job_id"], claim["lease_token"], "data_quality", {"status": "healthy"},
        dependency_hashes={"market_data": upstream["payload_hash"]},
        worker_id="worker-a",
    )
    audit = artifacts.audit_research_phase_artifact_lineage(job["job_id"])
    assert audit["lineage_healthy"] is True
    assert audit["verified"] == 2
    assert downstream["payload_hash"] in {
        item["payload_hash"] for item in audit["items"]
    }


def test_lineage_audit_detects_orphaned_dependency(isolated_db):
    job, claim = _claim()
    upstream = artifacts.save_research_phase_artifact(
        job["job_id"], claim["lease_token"], "market_data", {"candles": []},
        worker_id="worker-a",
    )
    artifacts.save_research_phase_artifact(
        job["job_id"], claim["lease_token"], "data_quality", {"status": "healthy"},
        dependency_hashes={"market_data": upstream["payload_hash"]},
        worker_id="worker-a",
    )
    with database.get_connection() as connection:
        connection.execute(
            "DELETE FROM research_job_phase_artifacts WHERE job_id = ? AND phase = 'market_data'",
            (job["job_id"],),
        )
    audit = artifacts.audit_research_phase_artifact_lineage(job["job_id"])
    assert audit["lineage_healthy"] is False
    quality = next(item for item in audit["items"] if item["phase"] == "data_quality")
    assert "unresolved_dependency:market_data" in quality["lineage_errors"]


def test_lineage_audit_missing_job_returns_none(isolated_db):
    assert artifacts.audit_research_phase_artifact_lineage("missing") is None


def test_recovery_plan_excludes_artifacts_with_broken_lineage(isolated_db):
    job, claim = _claim()
    upstream = artifacts.save_research_phase_artifact(
        job["job_id"], claim["lease_token"], "market_data", {"candles": []},
        worker_id="worker-a",
    )
    artifacts.save_research_phase_artifact(
        job["job_id"], claim["lease_token"], "data_quality", {"status": "healthy"},
        dependency_hashes={"market_data": upstream["payload_hash"]},
        worker_id="worker-a",
    )
    with database.get_connection() as connection:
        connection.execute(
            "DELETE FROM research_job_phase_artifacts WHERE job_id = ? AND phase = 'market_data'",
            (job["job_id"],),
        )
    plan = artifacts.get_research_phase_recovery_plan(job["job_id"])
    assert plan["lineage_healthy"] is False
    assert plan["phases"]["data_quality"]["artifact_available"] is False


def test_artifact_with_non_finite_json_value_is_reported_not_raised(isolated_db):
    job, claim = _claim()
    saved = artifacts.save_research_phase_artifact(
        job["job_id"], claim["lease_token"], "market_data", {"safe": True},
        worker_id="worker-a",
    )
    with database.get_connection() as connection:
        connection.execute(
            "UPDATE research_job_phase_artifacts SET payload_json = ? WHERE artifact_id = ?",
            ('{"unsafe":NaN}', saved["artifact_id"]),
        )
    listing = artifacts.list_research_phase_artifacts(job["job_id"])
    assert listing["items"][0]["verified"] is False
    assert listing["items"][0]["verification_reason"] == "malformed_artifact"


def test_artifact_with_wrong_dependency_contract_is_rejected(isolated_db):
    job, claim = _claim()
    saved = artifacts.save_research_phase_artifact(
        job["job_id"], claim["lease_token"], "market_data", {"safe": True},
        worker_id="worker-a",
    )
    with database.get_connection() as connection:
        connection.execute(
            "UPDATE research_job_phase_artifacts SET dependency_hashes_json = ? WHERE artifact_id = ?",
            ('{"unexpected":"' + "a" * 64 + '"}', saved["artifact_id"]),
        )
    listing = artifacts.list_research_phase_artifacts(job["job_id"])
    assert listing["items"][0]["verified"] is False
    assert listing["items"][0]["verification_reason"] == "dependency_contract_mismatch"

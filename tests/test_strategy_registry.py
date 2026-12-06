import pytest

from app.db import database
from app.services import strategy_registry


def setup_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "kitt.db")


def test_strategy_versions_are_immutable_and_audited(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    definition = {"ema_fast": 20, "ema_slow": 50}
    saved = strategy_registry.register_strategy("KITT Research", "1.0.0", definition)
    assert saved["status"] == "draft"
    assert saved["integrity"]["status"] == "verified"

    duplicate = strategy_registry.register_strategy("KITT Research", "1.0.0", definition)
    assert duplicate["fingerprint"] == saved["fingerprint"]
    with pytest.raises(ValueError, match="different content"):
        strategy_registry.register_strategy(
            "KITT Research", "1.0.0", {"ema_fast": 21, "ema_slow": 50}
        )

    validated = strategy_registry.update_strategy_status(
        "KITT Research", "1.0.0", "validated", {"passed": True, "sample": 120}
    )
    assert validated["status"] == "validated"
    retired = strategy_registry.update_strategy_status(
        "KITT Research", "1.0.0", "retired"
    )
    assert retired["status"] == "retired"
    with pytest.raises(ValueError, match="lifecycle transition"):
        strategy_registry.update_strategy_status(
            "KITT Research", "1.0.0", "validated", {"passed": True}
        )


def test_strategy_detail_detects_definition_tampering(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    strategy_registry.register_strategy("KITT Research", "1.0.0", {"period": 20})
    with database.get_connection() as conn:
        conn.execute("""
            UPDATE kitt_strategy_versions
            SET definition_json = ?
            WHERE strategy_name = ? AND version = ?
        """, ('{"period":21}', "KITT Research", "1.0.0"))
    with pytest.raises(ValueError, match="integrity"):
        strategy_registry.get_strategy("KITT Research", "1.0.0")

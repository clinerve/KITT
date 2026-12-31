from contextlib import contextmanager
import sqlite3

import pytest

from app.services import long_trading_ownership as ownership


@pytest.fixture
def risk_db(tmp_path, monkeypatch):
    path = tmp_path / "long-risk.db"

    @contextmanager
    def connect():
        db = sqlite3.connect(path)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    monkeypatch.setattr(ownership, "get_connection", connect)
    binding = {"broker": "HEADWAY", "account_id": "demo-100", "server_name": "Headway-Demo"}
    bridge = {
        "profile_id": "profile-a", "connected": True, "authenticated": True,
        "broker": "HEADWAY", "account_id": "demo-100", "server": "Headway-Demo",
    }
    monkeypatch.setattr(ownership, "get_profile_broker", lambda profile_id: binding)
    monkeypatch.setattr(ownership, "get_bridge_status", lambda profile_id: bridge)
    ownership.initialise_long_trading_schema()
    ownership.bind_long_trading_account("profile-a")
    return path


def test_long_risk_limits_allow_half_percent_per_position_and_two_percent_total(risk_db):
    saved = ownership.set_long_trading_risk_limits(
        "profile-a", risk_percent=0.5, max_positions=3, max_total_risk_percent=2.0
    )
    assert saved["risk_percent"] == pytest.approx(0.5)
    assert saved["max_total_risk_percent"] == pytest.approx(2.0)
    with pytest.raises(ValueError, match="per-position risk"):
        ownership.set_long_trading_risk_limits(
            "profile-a", risk_percent=0.51, max_positions=3, max_total_risk_percent=2.0
        )

    with pytest.raises(ValueError, match="total risk"):
        ownership.set_long_trading_risk_limits(
            "profile-a", risk_percent=0.25, max_positions=3, max_total_risk_percent=2.01
        )


def test_five_percent_risk_table_migrates_down_and_preserves_settings(tmp_path, monkeypatch):
    path = tmp_path / "legacy-long-risk.db"

    @contextmanager
    def connect():
        db = sqlite3.connect(path)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE long_trading_risk_limits (
            profile_id TEXT NOT NULL, broker TEXT NOT NULL, broker_account_id TEXT NOT NULL,
            server_name TEXT NOT NULL,
            risk_percent REAL NOT NULL DEFAULT 0.25 CHECK(risk_percent >= 0.01 AND risk_percent <= 5.00),
            max_positions INTEGER NOT NULL DEFAULT 3 CHECK(max_positions BETWEEN 1 AND 10),
            max_total_risk_percent REAL NOT NULL DEFAULT 1.00 CHECK(max_total_risk_percent >= 0.01 AND max_total_risk_percent <= 5.00),
            updated_at TEXT NOT NULL,
            PRIMARY KEY(profile_id, broker, broker_account_id, server_name)
        )""")
        db.execute("INSERT INTO long_trading_risk_limits VALUES (?,?,?,?,?,?,?,?)",
                   ("profile-a", "HEADWAY", "demo-100", "Headway-Demo", 5.0, 4, 5.0, "old"))

    monkeypatch.setattr(ownership, "get_connection", connect)
    ownership.initialise_long_trading_schema()
    with connect() as db:
        row = db.execute("SELECT * FROM long_trading_risk_limits WHERE profile_id='profile-a'").fetchone()
        assert row["risk_percent"] == pytest.approx(0.5)
        assert row["max_total_risk_percent"] == pytest.approx(2.0)
        assert row["max_positions"] == 4
        assert row["updated_at"] == "old"
        db.execute("UPDATE long_trading_risk_limits SET risk_percent=0.5,max_total_risk_percent=2.0")

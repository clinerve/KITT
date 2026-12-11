from datetime import datetime, timezone
import uuid

import pytest

from app.services import quick_session_ownership as ownership


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    from app.db import database
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "ownership.db")
    ownership.initialise_quick_ownership_schema()


def _dependencies(monkeypatch, status="RUNNING", bridge=None):
    session_id = str(uuid.uuid4())
    monkeypatch.setattr(
        ownership, "get_quick_session",
        lambda requested: {"id": requested, "status": status},
    )
    monkeypatch.setattr(
        ownership, "get_profile_broker",
        lambda requested: {
            "broker": "HEADWAY", "account_id": "6475712", "server_name": "Headway-Demo"
        },
    )
    snapshot = bridge or {
        "profile_id": "default", "broker": "HEADWAY", "account_id": "6475712",
        "server": "Headway-Demo", "connected": True, "authenticated": True, "positions": [],
    }
    monkeypatch.setattr(ownership, "get_bridge_status", lambda requested: snapshot)
    return session_id


def test_bind_persists_broker_identity_and_stable_tags(isolated_db, monkeypatch):
    session_id = _dependencies(monkeypatch)
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    first = ownership.bind_quick_session_ownership(session_id, "default", now=now)
    second = ownership.bind_quick_session_ownership(session_id, "default")
    assert first == second
    assert first["broker_account_id"] == "6475712"
    assert first["server_name"] == "Headway-Demo"
    assert 1 <= first["magic_number"] <= ownership.MAX_MT5_MAGIC
    assert first["comment_tag"].startswith("KQ")
    assert first["created_at"] == now.isoformat()


@pytest.mark.parametrize("status", ["CLOSING", "COMPLETED", "FAILED"])
def test_only_running_sessions_can_be_bound(isolated_db, monkeypatch, status):
    session_id = _dependencies(monkeypatch, status=status)
    with pytest.raises(ValueError, match="RUNNING"):
        ownership.bind_quick_session_ownership(session_id, "default")


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"connected": False}, "fresh authenticated MT5 bridge"),
        ({"authenticated": False}, "fresh authenticated MT5 bridge"),
        ({"account_id": "wrong"}, "does not match"),
        ({"server": "Other-Server"}, "server does not match"),
    ],
)
def test_binding_fails_closed_on_stale_or_mismatched_bridge(
    isolated_db, monkeypatch, overrides, message
):
    snapshot = {
        "profile_id": "default", "broker": "HEADWAY", "account_id": "6475712",
        "server": "Headway-Demo", "connected": True, "authenticated": True,
    }
    snapshot.update(overrides)
    session_id = _dependencies(monkeypatch, bridge=snapshot)
    with pytest.raises(ValueError, match=message):
        ownership.bind_quick_session_ownership(session_id, "default")


def test_session_cannot_be_rebound_to_another_broker_account(isolated_db, monkeypatch):
    session_id = _dependencies(monkeypatch)
    ownership.bind_quick_session_ownership(session_id, "default")
    monkeypatch.setattr(
        ownership, "get_profile_broker",
        lambda requested: {
            "broker": "EXNESS", "account_id": "998877", "server_name": "Exness-MT5"
        },
    )
    monkeypatch.setattr(
        ownership, "get_bridge_status",
        lambda requested: {
            "profile_id": requested, "broker": "EXNESS", "account_id": "998877",
            "server": "Exness-MT5", "connected": True, "authenticated": True,
        },
    )
    with pytest.raises(ValueError, match="cannot be rebound"):
        ownership.bind_quick_session_ownership(session_id, "other")


def test_reconciliation_matches_magic_and_comment_and_ignores_manual_positions(
    isolated_db, monkeypatch
):
    session_id = _dependencies(monkeypatch)
    binding = ownership.bind_quick_session_ownership(session_id, "default")
    own = {
        "ticket": "1001", "position_id": "9001", "symbol": "XAUUSD",
        "magic": binding["magic_number"], "comment": binding["comment_tag"],
    }
    manual = {"ticket": "1002", "symbol": "EURUSD", "magic": 0, "comment": "manual"}
    result = ownership.identify_session_positions(session_id, {
        "profile_id": "default", "broker": "HEADWAY", "account_id": "6475712",
        "server": "Headway-Demo", "connected": True, "authenticated": True,
        "positions": [own, manual],
    })
    assert result["owned_positions"] == [own]
    assert result["owned_position_count"] == 1
    assert result["ownership_verified"] is True
    assert result["order_submission_enabled"] is False
    assert result["position_closure_enabled"] is False


@pytest.mark.parametrize("partial", ["magic", "comment"])
def test_reconciliation_blocks_partial_tag_matches(isolated_db, monkeypatch, partial):
    session_id = _dependencies(monkeypatch)
    binding = ownership.bind_quick_session_ownership(session_id, "default")
    position = {
        "ticket": "1001", "symbol": "XAUUSD",
        "magic": binding["magic_number"] if partial == "magic" else 0,
        "comment": "wrong" if partial == "magic" else binding["comment_tag"],
    }
    with pytest.raises(ValueError, match="ownership is ambiguous"):
        ownership.identify_session_positions(session_id, {
            "profile_id": "default", "broker": "HEADWAY", "account_id": "6475712",
            "server": "Headway-Demo", "connected": True, "authenticated": True,
            "positions": [position],
        })


def test_reconciliation_rejects_wrong_account_and_stale_bridge(isolated_db, monkeypatch):
    session_id = _dependencies(monkeypatch)
    ownership.bind_quick_session_ownership(session_id, "default")
    base = {
        "profile_id": "default", "broker": "HEADWAY", "account_id": "6475712",
        "server": "Headway-Demo", "connected": True, "authenticated": True, "positions": [],
    }
    wrong = dict(base, account_id="different")
    with pytest.raises(ValueError, match="does not match"):
        ownership.identify_session_positions(session_id, wrong)
    stale = dict(base, connected=False)
    with pytest.raises(ValueError, match="Fresh authenticated"):
        ownership.identify_session_positions(session_id, stale)


def test_reconciliation_rejects_duplicate_position_tickets(isolated_db, monkeypatch):
    session_id = _dependencies(monkeypatch)
    binding = ownership.bind_quick_session_ownership(session_id, "default")
    position = {
        "ticket": "1001", "symbol": "XAUUSD",
        "magic": binding["magic_number"], "comment": binding["comment_tag"],
    }
    with pytest.raises(ValueError, match="duplicate ticket"):
        ownership.identify_session_positions(session_id, {
            "profile_id": "default", "broker": "HEADWAY", "account_id": "6475712",
            "server": "Headway-Demo", "connected": True, "authenticated": True,
            "positions": [position, position],
        })


def test_reconciliation_requires_existing_session_ownership(isolated_db):
    with pytest.raises(ValueError, match="no persisted broker ownership"):
        ownership.identify_session_positions(str(uuid.uuid4()), {})

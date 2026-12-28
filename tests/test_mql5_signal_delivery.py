from contextlib import contextmanager
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from app.live import signal_delivery as delivery


@pytest.fixture
def signal_db(tmp_path, monkeypatch):
    monkeypatch.setattr(
        delivery, "assess_market_entry_readiness",
        lambda symbol, bridge, **kwargs: {"ready": True, "policy": {"resume_blockers": []}},
    )
    path = tmp_path / "signals.db"

    @contextmanager
    def connect():
        db = sqlite3.connect(path)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    monkeypatch.setattr(delivery, "get_connection", connect)
    monkeypatch.setattr(
        delivery, "get_profile_broker",
        lambda profile_id: {
            "broker": "HEADWAY", "account_id": "demo-123", "server_name": "Headway-Demo",
        },
    )
    monkeypatch.setattr(
        delivery, "get_bridge_status",
        lambda profile_id: {
            "connected": True, "authenticated": True,
            "broker": "HEADWAY", "account_id": "demo-123", "server": "Headway-Demo",
            "instruments": [{
                "symbol": "EURUSD", "quote_usable": True,
                "bid": 1.1000, "ask": 1.1001,
            }],
        },
    )
    monkeypatch.setattr(
        delivery, "get_setup_lifecycle",
        lambda setup_id: {"status": "PENDING"},
    )
    delivery.initialise_signal_delivery_schema()
    return path


def approved_risk_assessment():
    return {
        "decision": "approved_for_delivery",
        "checks": {"test_gate": True},
        "execution_enabled": False,
        "atr": 0.001,
    }


def approved_setup(**overrides):
    setup = {
        "id": "setup-001",
        "symbol": "EURUSD",
        "direction": "BUY",
        "status": "PENDING",
        "source": "mt5_ea:headway:demo-123",
        "timeframe": "M15",
        "entry_price": 1.1000,
        "stop_loss": 1.0950,
        "target_1": 1.1050,
        "target_2": 1.1100,
        "target_3": None,
        "score": 88,
        "strategy_name": "KITT EMA Momentum Research",
        "strategy_version": "1.1.0",
        "candle_timestamp": "2026-12-11T10:00:00+00:00",
        "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat(),
    }
    setup.update(overrides)
    return setup



def test_long_signal_ownership_is_persisted_and_not_defaulted_to_quick(signal_db):
    signal = delivery.publish_approved_signal(
        "profile-a", approved_setup(),
        risk_assessment=approved_risk_assessment(),
        approval_ref="long-risk-001",
        owner_strategy="LONG",
    )
    assert signal["owner_strategy"] == "LONG"
    with delivery.get_connection() as db:
        row = db.execute(
            "SELECT owner_strategy FROM live_bridge_signals WHERE signal_id=?",
            (signal["signal_id"],),
        ).fetchone()
    assert row["owner_strategy"] == "LONG"


def test_signal_publish_requires_explicit_risk_approval(signal_db):
    with pytest.raises(ValueError, match="complete approved delivery-risk assessment"):
        delivery.publish_approved_signal(
            "profile-a", approved_setup(),
            risk_assessment={"decision": "rejected", "checks": {"gate": False}, "execution_enabled": False}, approval_ref="risk-001",
        )


def test_signal_publish_is_idempotent_per_profile_and_setup(signal_db):
    setup = approved_setup()
    first = delivery.publish_approved_signal(
        "profile-a", setup, risk_assessment=approved_risk_assessment(), approval_ref="risk-001",
    )
    second = delivery.publish_approved_signal(
        "profile-a", setup, risk_assessment=approved_risk_assessment(), approval_ref="risk-001",
    )
    assert first["signal_id"] == second["signal_id"]
    assert first["state"] == "QUEUED"


def test_signal_delivery_requires_matching_live_authenticated_terminal(signal_db, monkeypatch):
    monkeypatch.setattr(
        delivery, "get_bridge_status",
        lambda profile_id: {
            "connected": False, "authenticated": False,
            "broker": "HEADWAY", "account_id": "demo-123",
        },
    )
    with pytest.raises(ValueError, match="fresh authenticated MT5 terminal matching"):
        delivery.poll_signals("profile-a")


def test_signal_poll_and_ack_are_idempotent_and_read_only(signal_db):
    published = delivery.publish_approved_signal(
        "profile-a", approved_setup(),
        risk_assessment=approved_risk_assessment(), approval_ref="risk-002",
    )
    first = delivery.poll_signals("profile-a")
    second = delivery.poll_signals("profile-a")
    assert first["count"] == second["count"] == 1
    assert first["signals"][0]["signal_id"] == published["signal_id"]
    assert second["signals"][0]["delivery_count"] == 2
    assert first["order_submission_enabled"] is False
    with delivery.get_connection() as db:
        audit_row = db.execute(
            "SELECT risk_assessment_json FROM live_bridge_signals WHERE signal_id=?",
            (published["signal_id"],),
        ).fetchone()
    assert json.loads(audit_row["risk_assessment_json"])["decision"] == "approved_for_delivery"
    delivered = first["signals"][0]
    assert delivered["risk_approved"] is True
    assert delivered["account_id"] == "demo-123"
    assert delivered["broker"] == "HEADWAY"
    assert "approval_ref" not in delivered
    assert "acknowledgement" not in delivered
    assert "created_at" not in delivered

    ack = delivery.acknowledge_signal(
        "profile-a", published["signal_id"], outcome="RECEIVED",
    )
    repeated = delivery.acknowledge_signal(
        "profile-a", published["signal_id"], outcome="RECEIVED",
    )
    assert ack["state"] == "ACKNOWLEDGED"
    assert repeated["idempotent"] is True
    assert delivery.poll_signals("profile-a")["count"] == 0


def test_signal_acknowledgement_cannot_cross_profile_boundary(signal_db):
    published = delivery.publish_approved_signal(
        "profile-a", approved_setup(),
        risk_assessment=approved_risk_assessment(), approval_ref="risk-003",
    )
    delivery.poll_signals("profile-a")
    with pytest.raises(ValueError, match="does not exist for this profile"):
        delivery.acknowledge_signal(
            "profile-b", published["signal_id"], outcome="RECEIVED",
        )


def test_signal_rejects_expired_setup_and_wrong_account_feed(signal_db):
    expired = approved_setup(
        expires_at=(datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    )
    with pytest.raises(ValueError, match="Expired"):
        delivery.publish_approved_signal(
            "profile-a", expired, risk_assessment=approved_risk_assessment(), approval_ref="risk-004",
        )
    wrong_source = approved_setup(source="mt5_ea:headway:other-account")
    with pytest.raises(ValueError, match="does not match"):
        delivery.publish_approved_signal(
            "profile-a", wrong_source, risk_assessment=approved_risk_assessment(), approval_ref="risk-005",
        )


def test_signal_rejects_non_finite_prices_and_wrong_side_targets(signal_db):
    bad = approved_setup(target_1=float("nan"))
    with pytest.raises(ValueError, match="finite and positive"):
        delivery.publish_approved_signal(
            "profile-a", bad, risk_assessment=approved_risk_assessment(), approval_ref="risk-006",
        )
    bad_target = approved_setup(target_1=1.0990)
    with pytest.raises(ValueError, match="wrong side of entry"):
        delivery.publish_approved_signal(
            "profile-a", bad_target, risk_assessment=approved_risk_assessment(), approval_ref="risk-007",
        )


def test_expired_signal_acknowledgement_persists_terminal_state(signal_db):
    published = delivery.publish_approved_signal(
        "profile-a", approved_setup(),
        risk_assessment=approved_risk_assessment(), approval_ref="risk-008",
    )
    delivery.poll_signals("profile-a")
    with delivery.get_connection() as db:
        db.execute(
            "UPDATE live_bridge_signals SET expires_at=? WHERE signal_id=?",
            ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(), published["signal_id"]),
        )
    result = delivery.acknowledge_signal(
        "profile-a", published["signal_id"], outcome="RECEIVED",
    )
    assert result["state"] == "EXPIRED"
    with delivery.get_connection() as db:
        row = db.execute(
            "SELECT state FROM live_bridge_signals WHERE signal_id=?",
            (published["signal_id"],),
        ).fetchone()
    assert row["state"] == "EXPIRED"


def test_research_scan_delivery_gate_requires_aligned_context_fresh_feed_and_quote(signal_db, monkeypatch):
    monkeypatch.setattr(
        delivery, "get_bridge_status",
        lambda profile_id: {
            "connected": True, "authenticated": True,
            "broker": "HEADWAY", "account_id": "demo-123", "server": "Headway-Demo",
            "instruments": [{
                "symbol": "EURUSD", "quote_usable": True,
                "bid": 1.0999, "ask": 1.1001,
            }],
        },
    )
    monkeypatch.setattr(
        delivery, "market_data_freshness",
        lambda timestamp, timeframe: {"status": "fresh", "age_seconds": 10},
    )
    scan = {
        "setup": approved_setup(atr=0.001, stop_loss=1.0985, source="mt5_ea:headway:demo-123"),
        "setup_context": {"status": "context_aligned"},
    }
    result = delivery.publish_research_scan_if_eligible("profile-a", scan)
    assert result["status"] == "published"
    assert result["risk_assessment"]["decision"] == "approved_for_delivery"
    assert delivery.poll_signals("profile-a")["count"] == 1


def test_research_scan_delivery_gate_rejects_conflicting_context(signal_db, monkeypatch):
    monkeypatch.setattr(
        delivery, "get_bridge_status",
        lambda profile_id: {
            "connected": True, "authenticated": True,
            "broker": "HEADWAY", "account_id": "demo-123", "server": "Headway-Demo",
            "instruments": [{
                "symbol": "EURUSD", "quote_usable": True,
                "bid": 1.0999, "ask": 1.1001,
            }],
        },
    )
    monkeypatch.setattr(
        delivery, "market_data_freshness",
        lambda timestamp, timeframe: {"status": "fresh", "age_seconds": 10},
    )
    scan = {
        "setup": approved_setup(atr=0.001, source="mt5_ea:headway:demo-123"),
        "setup_context": {"status": "conflicting_evidence"},
    }
    result = delivery.publish_research_scan_if_eligible("profile-a", scan)
    assert result["status"] == "not_eligible"
    assert "context_aligned" in result["failed_checks"]
    assert delivery.poll_signals("profile-a")["count"] == 0


def test_poll_rejects_setup_invalidated_after_publication(signal_db, monkeypatch):
    published = delivery.publish_approved_signal(
        "profile-a", approved_setup(),
        risk_assessment=approved_risk_assessment(), approval_ref="risk-009",
        owner_strategy="LONG",
    )
    monkeypatch.setattr(
        delivery, "get_setup_lifecycle",
        lambda setup_id: {"status": "INVALIDATED"},
    )
    result = delivery.poll_signals("profile-a")
    assert result["count"] == 0
    with delivery.get_connection() as db:
        row = db.execute(
            "SELECT state, acknowledgement FROM live_bridge_signals WHERE signal_id=?",
            (published["signal_id"],),
        ).fetchone()
    assert row["state"] == "REJECTED"
    assert "no longer eligible" in json.loads(row["acknowledgement"])["reason"]


def test_poll_rejects_signal_if_live_quote_has_crossed_stop(signal_db, monkeypatch):
    published = delivery.publish_approved_signal(
        "profile-a", approved_setup(),
        risk_assessment=approved_risk_assessment(), approval_ref="risk-010",
    )
    monkeypatch.setattr(
        delivery, "get_bridge_status",
        lambda profile_id: {
            "connected": True, "authenticated": True,
            "broker": "HEADWAY", "account_id": "demo-123", "server": "Headway-Demo",
            "instruments": [{
                "symbol": "EURUSD", "quote_usable": True,
                "bid": 1.0940, "ask": 1.0941,
            }],
        },
    )
    result = delivery.poll_signals("profile-a")
    assert result["count"] == 0
    with delivery.get_connection() as db:
        row = db.execute(
            "SELECT state, acknowledgement FROM live_bridge_signals WHERE signal_id=?",
            (published["signal_id"],),
        ).fetchone()
    assert row["state"] == "REJECTED"
    assert "crossed" in json.loads(row["acknowledgement"])["reason"]



def test_signal_rejects_targets_below_one_r_or_out_of_order(signal_db):
    weak_reward = approved_setup(target_1=1.1049)
    with pytest.raises(ValueError, match="less than 1R"):
        delivery.publish_approved_signal(
            "profile-a", weak_reward,
            risk_assessment=approved_risk_assessment(), approval_ref="risk-011",
        )
    out_of_order = approved_setup(target_2=1.1040)
    with pytest.raises(ValueError, match="progressively"):
        delivery.publish_approved_signal(
            "profile-a", out_of_order,
            risk_assessment=approved_risk_assessment(), approval_ref="risk-012",
        )



def test_signal_is_rejected_after_profile_account_binding_changes(signal_db, monkeypatch):
    published = delivery.publish_approved_signal(
        "profile-a", approved_setup(),
        risk_assessment=approved_risk_assessment(), approval_ref="risk-013",
    )
    monkeypatch.setattr(
        delivery, "get_profile_broker",
        lambda profile_id: {"broker": "HEADWAY", "account_id": "new-demo-account", "server_name": "Headway-Demo"},
    )
    monkeypatch.setattr(
        delivery, "get_bridge_status",
        lambda profile_id: {
            "connected": True, "authenticated": True,
            "broker": "HEADWAY", "account_id": "new-demo-account", "server": "Headway-Demo",
            "instruments": [{
                "symbol": "EURUSD", "quote_usable": True,
                "bid": 1.1000, "ask": 1.1001,
            }],
        },
    )
    result = delivery.poll_signals("profile-a")
    assert result["count"] == 0
    with delivery.get_connection() as db:
        row = db.execute(
            "SELECT state, acknowledgement FROM live_bridge_signals WHERE signal_id=?",
            (published["signal_id"],),
        ).fetchone()
    assert row["state"] == "REJECTED"
    assert "binding changed" in json.loads(row["acknowledgement"])["reason"]


def test_acknowledgement_rejects_signal_from_previous_account_binding(signal_db, monkeypatch):
    published = delivery.publish_approved_signal(
        "profile-a", approved_setup(),
        risk_assessment=approved_risk_assessment(), approval_ref="risk-014",
    )
    delivery.poll_signals("profile-a")
    monkeypatch.setattr(
        delivery, "get_profile_broker",
        lambda profile_id: {"broker": "HEADWAY", "account_id": "new-demo-account"},
    )
    with pytest.raises(ValueError, match="different broker/account/server binding"):
        delivery.acknowledge_signal(
            "profile-a", published["signal_id"], outcome="RECEIVED",
        )



def test_research_scan_publishes_for_live_terminal_but_never_enables_execution(signal_db, monkeypatch):
    monkeypatch.setattr(
        delivery, "get_profile_broker",
        lambda profile_id: {
            "broker": "HEADWAY", "account_id": "demo-123", "server_name": "Headway-Live",
        },
    )
    monkeypatch.setattr(
        delivery, "get_bridge_status",
        lambda profile_id: {
            "connected": True, "authenticated": True,
            "broker": "HEADWAY", "account_id": "demo-123", "server": "Headway-Live",
            "instruments": [{
                "symbol": "EURUSD", "quote_usable": True,
                "bid": 1.0999, "ask": 1.1001,
            }],
        },
    )
    monkeypatch.setattr(
        delivery, "market_data_freshness",
        lambda timestamp, timeframe: {"status": "fresh", "age_seconds": 10},
    )
    scan = {
        "setup": approved_setup(atr=0.001, stop_loss=1.0985, source="mt5_ea:headway:demo-123"),
        "setup_context": {"status": "context_aligned"},
    }
    result = delivery.publish_research_scan_if_eligible("profile-a", scan)
    assert result["status"] == "published"
    polled = delivery.poll_signals("profile-a")
    assert polled["count"] == 1
    assert polled["order_submission_enabled"] is False


def test_signal_is_rejected_after_same_account_moves_to_another_mt5_server(signal_db, monkeypatch):
    published = delivery.publish_approved_signal(
        "profile-a", approved_setup(),
        risk_assessment=approved_risk_assessment(), approval_ref="server-bound-signal",
    )
    delivery.poll_signals("profile-a")
    monkeypatch.setattr(
        delivery, "get_profile_broker",
        lambda profile_id: {
            "broker": "HEADWAY", "account_id": "demo-123", "server_name": "Headway-Live",
        },
    )
    monkeypatch.setattr(
        delivery, "get_bridge_status",
        lambda profile_id: {
            "connected": True, "authenticated": True,
            "broker": "HEADWAY", "account_id": "demo-123", "server": "Headway-Live",
            "instruments": [{
                "symbol": "EURUSD", "quote_usable": True,
                "bid": 1.1000, "ask": 1.1001,
            }],
        },
    )
    result = delivery.poll_signals("profile-a")
    assert result["count"] == 0
    with delivery.get_connection() as db:
        row = db.execute(
            "SELECT state,server_name,acknowledgement FROM live_bridge_signals WHERE signal_id=?",
            (published["signal_id"],),
        ).fetchone()
    assert row["state"] == "REJECTED"
    assert row["server_name"] == "Headway-Demo"
    assert "server binding changed" in json.loads(row["acknowledgement"])["reason"]


def test_signal_acknowledgement_rejects_same_account_on_different_server(signal_db, monkeypatch):
    published = delivery.publish_approved_signal(
        "profile-a", approved_setup(),
        risk_assessment=approved_risk_assessment(), approval_ref="server-bound-ack",
    )
    delivery.poll_signals("profile-a")
    monkeypatch.setattr(
        delivery, "get_profile_broker",
        lambda profile_id: {
            "broker": "HEADWAY", "account_id": "demo-123", "server_name": "Headway-Live",
        },
    )
    monkeypatch.setattr(
        delivery, "get_bridge_status",
        lambda profile_id: {
            "connected": True, "authenticated": True,
            "broker": "HEADWAY", "account_id": "demo-123", "server": "Headway-Live",
        },
    )
    with pytest.raises(ValueError, match="broker/account/server binding"):
        delivery.acknowledge_signal(
            "profile-a", published["signal_id"], outcome="RECEIVED",
        )

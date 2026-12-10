from app.db import database
from app.services import scan_deduplication


def _use_test_database(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "kitt.db")


def test_closed_candle_scan_is_claimed_once_and_completed_result_is_reused(monkeypatch, tmp_path):
    _use_test_database(monkeypatch, tmp_path)
    identity = {
        "source": "mt5_bridge:exness:123",
        "symbol": "EURUSD",
        "timeframe": "H1",
        "candle_timestamp": "2026-12-10T12:00:00+00:00",
    }

    first = scan_deduplication.claim_research_scan(**identity)
    second = scan_deduplication.claim_research_scan(**identity)

    assert first["claimed"] is True
    assert second["claimed"] is False
    assert second["state"] == "processing"
    assert second["scan_id"] == first["scan_id"]

    result = {"status": "completed", "research": {"cycle_id": "cycle-1"}}
    scan_deduplication.complete_research_scan(
        first["scan_id"], first["lease_token"], result
    )

    third = scan_deduplication.claim_research_scan(**identity)
    assert third["claimed"] is False
    assert third["state"] == "completed"
    assert third["result"] == result


def test_new_candle_or_different_broker_source_gets_a_distinct_scan(monkeypatch, tmp_path):
    _use_test_database(monkeypatch, tmp_path)
    base = {
        "source": "mt5_bridge:exness:123",
        "symbol": "EURUSD",
        "timeframe": "H1",
        "candle_timestamp": "2026-12-10T12:00:00+00:00",
    }
    first = scan_deduplication.claim_research_scan(**base)
    next_candle = scan_deduplication.claim_research_scan(
        **{**base, "candle_timestamp": "2026-12-10T13:00:00+00:00"}
    )
    other_broker = scan_deduplication.claim_research_scan(
        **{**base, "source": "mt5_bridge:headway:456"}
    )

    assert first["claimed"] is True
    assert next_candle["claimed"] is True
    assert other_broker["claimed"] is True
    assert len({
        first["scan_id"], next_candle["scan_id"], other_broker["scan_id"]
    }) == 3


def test_failed_scan_can_be_retried_with_a_new_lease(monkeypatch, tmp_path):
    _use_test_database(monkeypatch, tmp_path)
    identity = {
        "source": "mt5_bridge:headway:456",
        "symbol": "XAUUSD",
        "timeframe": "M15",
        "candle_timestamp": "2026-12-10T12:15:00+00:00",
    }
    first = scan_deduplication.claim_research_scan(**identity)
    scan_deduplication.fail_research_scan(
        first["scan_id"], first["lease_token"], "temporary research failure"
    )
    retry = scan_deduplication.claim_research_scan(**identity)

    assert retry["claimed"] is True
    assert retry["attempts"] == 2
    assert retry["lease_token"] != first["lease_token"]


def test_scan_history_filters_by_account_and_instrument(monkeypatch, tmp_path):
    _use_test_database(monkeypatch, tmp_path)
    scan_deduplication.claim_research_scan(
        "mt5_bridge:exness:123", "EURUSD", "H1", "2026-12-10T12:00:00+00:00"
    )
    scan_deduplication.claim_research_scan(
        "mt5_bridge:headway:456", "XAUUSD", "M15", "2026-12-10T12:15:00+00:00"
    )

    rows = scan_deduplication.list_research_scans(
        symbol="EURUSD", source="mt5_bridge:exness:123"
    )
    assert len(rows) == 1
    assert rows[0]["symbol"] == "EURUSD"
    assert rows[0]["source"] == "mt5_bridge:exness:123"

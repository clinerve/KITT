
from datetime import datetime, timedelta, timezone

import pytest

from app.services import market_snapshot


def sample_candles(timestamp=None):
    timestamp = timestamp or datetime.now(
        timezone.utc
    ).isoformat()

    return [
        {
            "timestamp": timestamp,
            "open": 1.1000,
            "high": 1.1050,
            "low": 1.0950,
            "close": 1.1020,
            "volume": 100,
            "source": "mt5_ea:headway:test-account",
        }
    ]


def test_snapshot_rejects_unknown_symbol():
    with pytest.raises(ValueError):
        market_snapshot.build_market_snapshot(
            "GBPUSD",
            "H1",
        )


def test_snapshot_rejects_unknown_timeframe():
    with pytest.raises(ValueError):
        market_snapshot.build_market_snapshot(
            "EURUSD",
            "M2",
        )


def test_snapshot_reports_missing_market_data(monkeypatch):
    monkeypatch.setattr(
        market_snapshot,
        "get_market_data",
        lambda *args, **kwargs: [],
    )
    monkeypatch.setattr(
        market_snapshot,
        "get_latest_feed_status",
        lambda **kwargs: [],
    )

    result = market_snapshot.build_market_snapshot(
        "EURUSD",
        "H1",
    )

    assert result["snapshot_status"] == "unavailable"
    assert result["candle_count"] == 0
    assert result["latest_candle"] is None
    assert result["quote"]["bid"] is None


def test_snapshot_reports_available_recent_candle(monkeypatch):
    monkeypatch.setattr(
        market_snapshot,
        "get_market_data",
        lambda *args, **kwargs: sample_candles(),
    )
    monkeypatch.setattr(
        market_snapshot,
        "get_latest_feed_status",
        lambda **kwargs: [],
    )

    result = market_snapshot.build_market_snapshot(
        "EURUSD",
        "H1",
    )

    assert result["snapshot_status"] == "available"
    assert result["latest_candle"]["close"] == 1.1020
    assert result["data_source"] == "mt5_ea:headway:test-account"
    assert result["latest_candle_is_closed"] is None


def test_snapshot_reports_stale_candle(monkeypatch):
    old_timestamp = (
        datetime.now(timezone.utc) - timedelta(hours=8)
    ).isoformat()

    monkeypatch.setattr(
        market_snapshot,
        "get_market_data",
        lambda *args, **kwargs: sample_candles(old_timestamp),
    )
    monkeypatch.setattr(
        market_snapshot,
        "get_latest_feed_status",
        lambda **kwargs: [],
    )

    result = market_snapshot.build_market_snapshot(
        "EURUSD",
        "H1",
    )

    assert result["snapshot_status"] == "stale"
    assert result["latest_candle_age_seconds"] > 3600


def test_snapshot_without_paired_bridge_keeps_quotes_unavailable_but_reports_candle_volume(monkeypatch):
    candles = sample_candles()
    monkeypatch.setattr(
        market_snapshot,
        "get_market_data",
        lambda *args, **kwargs: candles,
    )
    monkeypatch.setattr(
        market_snapshot,
        "get_latest_feed_status",
        lambda **kwargs: [],
    )

    result = market_snapshot.build_market_snapshot(
        "XAUUSD",
        "H1",
    )

    assert result["quote"]["bid"] is None
    assert result["quote"]["ask"] is None
    assert result["quote"]["spread"] is None
    assert result["quote"]["tick_volume"] == 100
    assert result["quote"]["tick_volume_time"] == candles[-1]["timestamp"]


def test_snapshot_marks_old_provider_check_as_stale(monkeypatch):
    old_check = (
        datetime.now(timezone.utc) - timedelta(hours=3)
    ).isoformat()

    monkeypatch.setattr(
        market_snapshot,
        "get_market_data",
        lambda *args, **kwargs: sample_candles(),
    )

    monkeypatch.setattr(
        market_snapshot,
        "get_latest_feed_status",
        lambda **kwargs: [{
            "provider": "mt5_ea",
            "status": "healthy",
            "checked_at": old_check,
            "message": "Previous successful check",
        }],
    )

    result = market_snapshot.build_market_snapshot(
        "EURUSD",
        "H1",
    )

    assert result["snapshot_status"] == "available"
    assert result["provider_recorded_status"] == "healthy"
    assert result["provider_status"] == "stale"
    assert result["provider_age_seconds"] > 7200


def test_snapshot_preserves_recent_provider_warning(monkeypatch):
    recent_check = datetime.now(
        timezone.utc
    ).isoformat()

    monkeypatch.setattr(
        market_snapshot,
        "get_market_data",
        lambda *args, **kwargs: sample_candles(),
    )

    monkeypatch.setattr(
        market_snapshot,
        "get_latest_feed_status",
        lambda **kwargs: [{
            "provider": "test-provider",
            "status": "warning",
            "checked_at": recent_check,
            "message": "Provider returned a partial dataset",
        }],
    )

    result = market_snapshot.build_market_snapshot(
        "EURUSD",
        "H1",
    )

    assert result["provider_status"] == "warning"
    assert result["provider_recorded_status"] == "warning"
    assert result["provider_age_seconds"] is not None


def test_snapshot_closed_only_excludes_open_and_unknown_candles(monkeypatch):
    candles = [
        {**sample_candles("2026-01-01T00:00:00Z")[0], "is_closed": True},
        {**sample_candles("2026-01-01T01:00:00Z")[0], "is_closed": False},
        {**sample_candles("2026-01-01T02:00:00Z")[0], "is_closed": None},
    ]
    captured = {}

    def get_data(symbol, timeframe, limit, closed_only=False, source=None, through_timestamp=None):
        captured["closed_only"] = closed_only
        captured["through_timestamp"] = through_timestamp
        return [c for c in candles if c["is_closed"] is True] if closed_only else candles

    monkeypatch.setattr(market_snapshot, "get_market_data", get_data)
    monkeypatch.setattr(market_snapshot, "get_latest_feed_status", lambda **kwargs: [])

    result = market_snapshot.build_market_snapshot("EURUSD", "H1", closed_only=True)

    assert captured["closed_only"] is True
    assert result["candle_count"] == 1
    assert result["latest_candle_is_closed"] is True
    assert result["closed_candle_count"] == 1
    assert result["closed_only_filter_applied"] is True


def test_snapshot_excludes_legacy_and_external_sources(monkeypatch):
    rows = [
        {**sample_candles("2026-12-14T10:00:00Z")[0], "source": "provider:http_json"},
        {**sample_candles("2026-12-14T11:00:00Z")[0], "source": "mt5_ea:headway:123"},
    ]
    monkeypatch.setattr(market_snapshot, "get_market_data", lambda *args, **kwargs: rows)
    monkeypatch.setattr(
        market_snapshot, "get_latest_feed_status",
        lambda **kwargs: [{
            "provider": "mt5_ea", "status": "healthy",
            "checked_at": datetime.now(timezone.utc).isoformat(),
        }],
    )

    result = market_snapshot.build_market_snapshot("EURUSD", "H1")

    assert result["market_data_authority"] == "MT5_ONLY"
    assert result["non_mt5_sources_eligible"] is False
    assert result["data_source"] == "mt5_ea:headway:123"
    assert result["candle_count"] == 1


def test_snapshot_rejects_explicit_non_mt5_source(monkeypatch):
    monkeypatch.setattr(
        market_snapshot, "get_market_data",
        lambda *args, **kwargs: pytest.fail("Non-MT5 source must not be queried."),
    )
    monkeypatch.setattr(market_snapshot, "get_latest_feed_status", lambda **kwargs: [])

    result = market_snapshot.build_market_snapshot(
        "EURUSD", "H1", source="provider:http_json",
    )

    assert result["snapshot_status"] == "unavailable"
    assert result["data_source"] is None



def test_snapshot_uses_authenticated_paired_mt5_quote_and_candle_tick_volume(monkeypatch):
    monkeypatch.setattr(
        market_snapshot,
        "get_market_data",
        lambda *args, **kwargs: sample_candles(),
    )
    monkeypatch.setattr(market_snapshot, "get_latest_feed_status", lambda **kwargs: [])
    monkeypatch.setattr(
        market_snapshot,
        "get_bridge_status",
        lambda profile_id: {
            "broker": "HEADWAY",
            "account_id": "6475712",
            "connected": True,
            "instruments": [{
                "symbol": "EURUSD",
                "broker_symbol": "EURUSD",
                "bid": 1.07846,
                "ask": 1.07853,
                "point": 0.00001,
                "tick_time_msc": 1797228000000,
                "quote_age_seconds": 0.4,
                "quote_fresh": True,
                "quote_usable": True,
            }],
        },
    )

    result = market_snapshot.build_market_snapshot(
        "EURUSD",
        "H1",
        source="mt5_ea:headway:6475712",
    )

    quote = result["quote"]
    assert quote["bid"] == 1.07846
    assert quote["ask"] == 1.07853
    assert quote["spread"] == pytest.approx(0.00007)
    assert quote["spread_points"] == pytest.approx(7.0)
    assert quote["tick_volume"] == 100
    assert quote["provider"] == "mt5_ea"
    assert quote["quote_usable"] is True
    assert quote["order_book"] is None
    assert quote["order_book_availability"] == "not_supplied_by_mt5_bridge"


def test_snapshot_never_uses_quote_from_a_different_paired_account(monkeypatch):
    monkeypatch.setattr(
        market_snapshot,
        "get_market_data",
        lambda *args, **kwargs: sample_candles(),
    )
    monkeypatch.setattr(market_snapshot, "get_latest_feed_status", lambda **kwargs: [])
    monkeypatch.setattr(
        market_snapshot,
        "get_bridge_status",
        lambda profile_id: {
            "broker": "HEADWAY",
            "account_id": "different-account",
            "connected": True,
            "instruments": [{
                "symbol": "EURUSD",
                "bid": 1.07846,
                "ask": 1.07853,
                "point": 0.00001,
                "quote_fresh": True,
                "quote_usable": True,
            }],
        },
    )

    result = market_snapshot.build_market_snapshot(
        "EURUSD",
        "H1",
        source="mt5_ea:headway:6475712",
    )

    assert result["quote"]["bid"] is None
    assert result["quote"]["ask"] is None
    assert result["quote"]["availability"] == "not_supplied"

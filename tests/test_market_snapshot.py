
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
            "source": "test-import",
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
    assert result["data_source"] == "test-import"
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


def test_snapshot_keeps_quote_fields_unavailable(monkeypatch):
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
        "XAUUSD",
        "H1",
    )

    assert result["quote"]["bid"] is None
    assert result["quote"]["ask"] is None
    assert result["quote"]["spread"] is None
    assert result["quote"]["tick_volume"] is None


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
            "provider": "test-provider",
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

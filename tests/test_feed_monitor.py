from app.services import feed_monitor


def test_feed_status_filters_exact_source_before_latest_deduplication(monkeypatch, tmp_path):
    monkeypatch.setattr(feed_monitor, "DB_PATH", tmp_path / "feed-status.sqlite3")

    feed_monitor.record_feed_result(
        provider="mt5_bridge",
        symbol="EURUSD",
        timeframe="H1",
        status="healthy",
        details={"source": "mt5_bridge:exness:111"},
    )
    feed_monitor.record_feed_result(
        provider="mt5_bridge",
        symbol="EURUSD",
        timeframe="H1",
        status="failed",
        details={"source": "mt5_bridge:headway:222"},
    )

    exness = feed_monitor.get_latest_feed_status(
        symbol="EURUSD",
        timeframe="H1",
        provider="mt5_bridge",
        source="mt5_bridge:exness:111",
    )
    headway = feed_monitor.get_latest_feed_status(
        symbol="EURUSD",
        timeframe="H1",
        provider="mt5_bridge",
        source="mt5_bridge:headway:222",
    )

    assert len(exness) == 1
    assert exness[0]["status"] == "healthy"
    assert exness[0]["details"]["source"] == "mt5_bridge:exness:111"
    assert len(headway) == 1
    assert headway[0]["status"] == "failed"
    assert headway[0]["details"]["source"] == "mt5_bridge:headway:222"


def test_feed_status_returns_only_latest_record_per_provider_symbol_timeframe(monkeypatch, tmp_path):
    monkeypatch.setattr(feed_monitor, "DB_PATH", tmp_path / "feed-status.sqlite3")

    feed_monitor.record_feed_result(
        provider="test",
        symbol="XAUUSD",
        timeframe="M15",
        status="warning",
        details={"source": "one"},
    )
    feed_monitor.record_feed_result(
        provider="test",
        symbol="XAUUSD",
        timeframe="M15",
        status="healthy",
        details={"source": "one"},
    )

    records = feed_monitor.get_latest_feed_status(
        symbol="XAUUSD",
        timeframe="M15",
    )

    assert len(records) == 1
    assert records[0]["status"] == "healthy"

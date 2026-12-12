from app.api import feed_routes


def test_feed_status_passes_exact_source_filter(monkeypatch):
    captured = {}
    monkeypatch.setattr(feed_routes, "get_feed_summary", lambda: {"tracked_feeds": 1})

    def fake_latest(symbol=None, timeframe=None, provider=None, source=None):
        captured.update({"symbol": symbol, "timeframe": timeframe, "provider": provider, "source": source})
        return [{"provider": "mt5_ea", "symbol": symbol, "timeframe": timeframe, "status": "failed"}]

    monkeypatch.setattr(feed_routes, "get_latest_feed_status", fake_latest)
    result = feed_routes.feed_status(
        symbol="XAUUSD",
        timeframe="M1",
        source="mt5_ea:headway:6475712",
    )

    assert captured == {
        "symbol": "XAUUSD",
        "timeframe": "M1",
        "provider": None,
        "source": "mt5_ea:headway:6475712",
    }
    assert result["source_filter"] == "mt5_ea:headway:6475712"
    assert result["feeds"][0]["status"] == "failed"

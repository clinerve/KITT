from app.market_data.providers.http_json import HTTPJSONMarketDataProvider


def test_provider_reports_missing_endpoint_as_not_configured(monkeypatch):
    monkeypatch.delenv("KITT_MARKET_DATA_URL", raising=False)
    provider = HTTPJSONMarketDataProvider()

    assert provider.health_check()["configured"] is False
    assert provider.health_check()["status"] == "not_configured"


def test_provider_requires_https_endpoint(monkeypatch):
    monkeypatch.setenv("KITT_MARKET_DATA_URL", "http://example.test/candles")
    provider = HTTPJSONMarketDataProvider()

    try:
        provider._build_url("EURUSD", "H1", 100)
    except ValueError as error:
        assert "HTTPS" in str(error)
    else:
        raise AssertionError("An insecure HTTP endpoint must be rejected.")


def test_provider_builds_encoded_query_parameters(monkeypatch):
    monkeypatch.setenv("KITT_MARKET_DATA_URL", "https://data.example.test/candles?key=value")
    provider = HTTPJSONMarketDataProvider()

    url = provider._build_url("EURUSD", "M15", 250)

    assert url.startswith("https://data.example.test/candles?key=value&")
    assert "symbol=EURUSD" in url
    assert "timeframe=M15" in url
    assert "limit=250" in url


def test_provider_preserves_candle_finality_metadata(monkeypatch):
    monkeypatch.setenv("KITT_MARKET_DATA_URL", "https://data.example.test/candles")
    provider = HTTPJSONMarketDataProvider()
    rows = provider._extract_candles({
        "candles": [
            {"timestamp": "2026-01-01T00:00:00Z", "open": 1, "high": 2, "low": 0.5, "close": 1.5, "is_closed": True},
            {"timestamp": "2026-01-01T01:00:00Z", "open": 1, "high": 2, "low": 0.5, "close": 1.5, "is_closed": False},
        ]
    })
    assert [row.get("is_closed") for row in rows] == [True, False]


def test_provider_maps_configured_candle_fields(monkeypatch):
    monkeypatch.setenv("KITT_MARKET_DATA_URL", "https://data.example.test/candles")
    monkeypatch.setenv("KITT_FIELD_TIMESTAMP", "time")
    monkeypatch.setenv("KITT_FIELD_OPEN", "o")
    monkeypatch.setenv("KITT_FIELD_HIGH", "h")
    monkeypatch.setenv("KITT_FIELD_LOW", "l")
    monkeypatch.setenv("KITT_FIELD_CLOSE", "c")
    monkeypatch.setenv("KITT_FIELD_VOLUME", "v")
    provider = HTTPJSONMarketDataProvider()

    candles = provider._extract_candles({
        "candles": [{
            "time": "2026-01-01T00:00:00Z",
            "o": 1.0,
            "h": 1.2,
            "l": 0.9,
            "c": 1.1,
            "v": 42,
        }]
    })
    mapped = []
    for row in candles:
        mapped.append({
            standard: row.get(source)
            for standard, source in provider.field_map.items()
        })

    assert mapped == [{
        "timestamp": "2026-01-01T00:00:00Z",
        "open": 1.0,
        "high": 1.2,
        "low": 0.9,
        "close": 1.1,
        "volume": 42,
        "is_closed": None,
    }]



def test_feed_normalizer_preserves_order_and_duplicates_for_integrity_checks():
    from app.services.live_market_feed import _normalise_candles
    from app.services.data_quality import inspect_candles

    rows = [
        {"timestamp": "2026-01-01T01:00:00Z", "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 1, "is_closed": True},
        {"timestamp": "2026-01-01T00:00:00Z", "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 1, "is_closed": True},
        {"timestamp": "2026-01-01T00:00:00Z", "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 1, "is_closed": True},
    ]

    normalized = _normalise_candles(rows)

    assert len(normalized) == 3
    assert normalized[0]["timestamp"] > normalized[1]["timestamp"]
    quality = inspect_candles(normalized, "H1")
    assert quality["out_of_order"] is True
    assert quality["duplicate_count"] == 1
    assert quality["status"] == "warning"


def test_feed_normalizer_rejects_ambiguous_finality_values():
    import pytest
    from app.services.live_market_feed import _normalise_candles

    row = {
        "timestamp": "2026-01-01T00:00:00Z",
        "open": 1, "high": 2, "low": 0.5, "close": 1.5,
        "volume": 1, "is_closed": "maybe",
    }
    with pytest.raises(ValueError, match="Invalid candle is_closed"):
        _normalise_candles([row])


def test_market_data_registry_exposes_only_mt5_push_bridge():
    import pytest
    from app.market_data.providers.registry import get_provider, list_providers

    providers = list_providers()
    assert [item["provider"] for item in providers] == ["mt5_ea"]
    assert providers[0]["status"] == "bridge_push_only"

    with pytest.raises(ValueError, match="authenticated MT5 bridge"):
        get_provider("http_json")

    with pytest.raises(RuntimeError, match="push-only"):
        get_provider("mt5_ea")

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

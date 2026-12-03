from app.services import strategy as strategy_service


def test_strategy_service_unwraps_dataset(monkeypatch):
    candles = [
        {"timestamp": "2026-01-01T00:00:00+00:00"}
    ] * 100

    dataset = {
        "candles": candles,
        "source": "test_source",
        "available_sources": ["test_source"],
    }

    monkeypatch.setattr(
        strategy_service,
        "load_candles",
        lambda **kwargs: dataset,
    )

    monkeypatch.setattr(
        strategy_service,
        "validate_dataset_integrity",
        lambda data: {"valid": True, "errors": []},
    )

    def fake_evaluate_strategy(data):
        assert data is candles
        return {
            "status": "ready",
            "signal": "bullish_watch",
            "execution_enabled": False,
        }

    monkeypatch.setattr(
        strategy_service,
        "evaluate_strategy",
        fake_evaluate_strategy,
    )

    result = strategy_service.get_strategy_analysis(
        symbol="EURUSD",
        timeframe="H1",
    )

    assert result["status"] == "ready"
    assert result["candle_count"] == 100
    assert result["source"] == "test_source"
    assert result["data_quality"]["status"] == "passed"


def test_strategy_service_handles_empty_dataset(monkeypatch):
    monkeypatch.setattr(
        strategy_service,
        "load_candles",
        lambda **kwargs: {
            "candles": [],
            "source": None,
            "available_sources": [],
        },
    )

    result = strategy_service.get_strategy_analysis(
        symbol="EURUSD",
        timeframe="H1",
    )

    assert result["status"] == "no_data"
    assert result["signal"] == "no_signal"
    assert result["execution_enabled"] is False

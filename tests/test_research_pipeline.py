from app.services import research_pipeline


def _bullish_structure_candles():
    from datetime import datetime, timedelta, timezone

    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = [
        {
            "timestamp": (start + timedelta(minutes=index)).isoformat(),
            "open": 7.0,
            "high": 10.0,
            "low": 5.0,
            "close": 8.0,
        }
        for index in range(30)
    ]
    candles[5]["high"] = 15.0
    candles[5]["close"] = 9.0
    candles[12]["high"] = 17.0
    candles[12]["close"] = 9.0
    candles[8]["low"] = 3.0
    candles[8]["close"] = 7.0
    candles[18]["low"] = 4.0
    candles[18]["close"] = 7.0
    return candles


def test_research_cycle_returns_structured_report(monkeypatch):
    monkeypatch.setattr(
        research_pipeline,
        "build_market_snapshot",
        lambda **kwargs: {
            "symbol": kwargs["symbol"],
            "timeframe": kwargs["timeframe"],
            "snapshot_status": "available",
            "quality": {"status": "healthy", "errors": [], "warnings": []},
            "candle_count": 300,
        },
    )
    monkeypatch.setattr(
        research_pipeline,
        "get_market_data",
        lambda **kwargs: _bullish_structure_candles(),
    )
    monkeypatch.setattr(
        research_pipeline,
        "get_multi_timeframe_analysis",
        lambda **kwargs: {
            "status": "available",
            "agreement": "bullish",
            "timeframes_available": 4,
            "results": {
                "M15": {"status": "available", "direction": "bullish", "momentum": "positive"},
                "H1": {"status": "available", "direction": "bullish"},
                "H4": {"status": "available", "direction": "bullish"},
                "D1": {"status": "available", "direction": "bullish"},
            },
        },
    )
    monkeypatch.setattr(research_pipeline, "record_activity", lambda **kwargs: 42)
    monkeypatch.setattr(
        research_pipeline,
        "persist_research_cycle",
        lambda report: {"persisted": True, "cycle_id": report["cycle_id"]},
    )

    result = research_pipeline.run_research_cycle(
        symbol="EURUSD",
        timeframe="M15",
        limit=300,
    )

    assert result["status"] == "completed"
    assert result["symbol"] == "EURUSD"
    assert result["timeframe"] == "M15"
    assert result["snapshot"]["snapshot_status"] == "available"
    assert result["multi_timeframe"]["agreement"] == "bullish"
    assert result["evidence"]["score"] is not None
    assert result["evidence_inputs"]["primary_trend"] == "bullish"
    assert result["evidence_inputs"]["primary_momentum"] == "bullish"
    assert result["evidence_inputs"]["context_timeframe_agreement"] == "bullish"
    assert result["structure"]["classification"] == "higher_high_higher_low"
    assert result["evidence_inputs"]["structure"] == "bullish"
    assert result["evidence"]["components"]["structure"]["available"] is True
    assert result["evidence"]["components"]["volatility"]["available"] is False
    assert result["audit"]["recorded"] is True
    assert result["audit"]["event_id"] == 42
    assert result["interpretation"]["setup_created"] is False
    assert result["interpretation"]["automatic_execution"] is False
    assert result["persistence"]["persisted"] is True


def test_research_cycle_handles_missing_market_data(monkeypatch):
    monkeypatch.setattr(
        research_pipeline,
        "build_market_snapshot",
        lambda **kwargs: {
            "snapshot_status": "unavailable",
            "quality": {"status": "warning", "errors": [], "warnings": ["No candles are available."]},
        },
    )
    monkeypatch.setattr(
        research_pipeline,
        "get_multi_timeframe_analysis",
        lambda **kwargs: {
            "status": "insufficient_data",
            "agreement": "unavailable",
            "timeframes_available": 0,
            "results": {},
        },
    )
    monkeypatch.setattr(research_pipeline, "record_activity", lambda **kwargs: 43)
    monkeypatch.setattr(
        research_pipeline,
        "persist_research_cycle",
        lambda report: {"persisted": True, "cycle_id": report["cycle_id"]},
    )

    result = research_pipeline.run_research_cycle(symbol="XAUUSD", timeframe="H1")
    assert result["status"] == "no_market_data"
    assert result["evidence"]["score"] is None
    assert result["structure"]["status"] == "unavailable"
    assert result["audit"]["recorded"] is True


def test_research_cycle_keeps_report_when_audit_fails(monkeypatch):
    monkeypatch.setattr(
        research_pipeline,
        "build_market_snapshot",
        lambda **kwargs: {
            "snapshot_status": "available",
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(research_pipeline, "get_market_data", lambda **kwargs: [])
    monkeypatch.setattr(
        research_pipeline,
        "get_multi_timeframe_analysis",
        lambda **kwargs: {
            "status": "available",
            "agreement": "neutral",
            "timeframes_available": 1,
            "results": {},
        },
    )

    def fail_audit(**kwargs):
        raise RuntimeError("Database unavailable")

    monkeypatch.setattr(research_pipeline, "record_activity", fail_audit)
    monkeypatch.setattr(
        research_pipeline,
        "persist_research_cycle",
        lambda report: {"persisted": True, "cycle_id": report["cycle_id"]},
    )

    result = research_pipeline.run_research_cycle(symbol="EURUSD", timeframe="H1")
    assert result["status"] == "completed"
    assert result["audit"]["recorded"] is False
    assert "Database unavailable" in result["audit"]["error"]


def test_research_cycle_rejects_unsupported_symbol():
    try:
        research_pipeline.run_research_cycle(symbol="GBPUSD", timeframe="H1")
    except ValueError as exc:
        assert "Unsupported research instrument" in str(exc)
    else:
        raise AssertionError("Unsupported symbol was accepted.")


def test_research_cycle_rejects_too_many_timeframes():
    try:
        research_pipeline.run_research_cycle(
            symbol="EURUSD",
            timeframe="M5",
            timeframes=["M1", "M5", "M15", "M30", "H1", "H4"],
        )
    except ValueError as exc:
        assert "at most five" in str(exc)
    else:
        raise AssertionError("Too many timeframes were accepted.")


def test_research_cycle_survives_history_persistence_failure(monkeypatch):
    monkeypatch.setattr(
        research_pipeline,
        "build_market_snapshot",
        lambda **kwargs: {
            "snapshot_status": "unavailable",
            "quality": {"status": "warning", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        research_pipeline,
        "get_multi_timeframe_analysis",
        lambda **kwargs: {
            "status": "insufficient_data",
            "agreement": "unknown",
            "timeframes_available": 0,
            "results": {},
        },
    )
    monkeypatch.setattr(research_pipeline, "record_activity", lambda **kwargs: 44)

    def fail_persistence(report):
        raise RuntimeError("History database unavailable")

    monkeypatch.setattr(research_pipeline, "persist_research_cycle", fail_persistence)
    result = research_pipeline.run_research_cycle(symbol="EURUSD", timeframe="H1")
    assert result["status"] == "no_market_data"
    assert result["persistence"]["persisted"] is False
    assert "History database unavailable" in result["persistence"]["error"]


def test_context_agreement_excludes_primary_timeframe():
    result = {"results": {
        "M15": {"status": "available", "direction": "bullish"},
        "H1": {"status": "available", "direction": "bearish"},
        "H4": {"status": "available", "direction": "bearish"},
    }}
    assert research_pipeline._context_agreement(result, "M15") == "bearish"


def test_context_agreement_is_unknown_without_context_data():
    result = {"results": {
        "M15": {"status": "available", "direction": "bullish"},
        "H1": {"status": "insufficient_data", "direction": "unavailable"},
    }}
    assert research_pipeline._context_agreement(result, "M15") == "unknown"


def test_momentum_is_normalised_to_directional_evidence():
    assert research_pipeline._momentum_direction("positive") == "bullish"
    assert research_pipeline._momentum_direction("negative") == "bearish"
    assert research_pipeline._momentum_direction("flat") == "neutral"
    assert research_pipeline._momentum_direction("missing") == "unknown"

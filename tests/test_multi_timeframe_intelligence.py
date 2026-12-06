from datetime import datetime, timedelta, timezone

from app.intelligence.multi_timeframe import analyse_multi_timeframe, analyse_timeframe


def candles(count=90, start_close=100.0, step=0.0):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = []
    for index in range(count):
        close = start_close + index * step
        rows.append({
            "timestamp": (start + timedelta(hours=index)).isoformat(),
            "open": close,
            "high": close + 0.5,
            "low": close - 0.5,
            "close": close,
        })
    return rows


def test_timeframe_direction_reports_insufficient_history():
    result = analyse_timeframe(candles(20))
    assert result["status"] == "insufficient_data"
    assert result["direction"] == "unavailable"


def test_multi_timeframe_includes_independent_structure_and_regime():
    rising = candles(step=0.1)
    falling = candles(start_close=110.0, step=-0.1)
    result = analyse_multi_timeframe(
        {"H1": rising, "H4": falling},
        ("H1", "H4"),
    )
    assert result["status"] == "available"
    assert result["intelligence_summary"]["coverage"]["trend"] == 2
    assert "structure" in result["results"]["H1"]
    assert "market_regime" in result["results"]["H1"]
    assert result["intelligence_summary"]["trend_agreement"] in {"mixed", "bullish", "bearish"}


def test_missing_timeframe_is_counted_as_missing_not_as_neutral():
    result = analyse_multi_timeframe(
        {"H1": candles(step=0.1)},
        ("H1", "H4"),
    )
    summary = result["intelligence_summary"]
    assert result["timeframes_available"] == 1
    assert summary["coverage"]["trend"] == 1
    assert summary["coverage"]["requested"] == 2
    assert result["results"]["H4"]["status"] == "insufficient_data"


def test_structure_trend_conflict_is_explicit_when_both_are_ready(monkeypatch):
    import app.intelligence.multi_timeframe as module

    monkeypatch.setattr(
        module,
        "_safe_structure",
        lambda data: {"status": "ready", "direction": "bearish"},
    )
    monkeypatch.setattr(
        module,
        "_safe_regime",
        lambda data: {"status": "ready", "regime": "trending", "volatility": "normal"},
    )
    result = analyse_multi_timeframe(
        {"H1": candles(step=0.1)},
        ("H1",),
    )
    conflicts = result["intelligence_summary"]["conflicts"]
    assert conflicts == [{
        "timeframe": "H1",
        "type": "trend_structure_conflict",
        "trend": "bullish",
        "structure": "bearish",
    }]


def test_summary_does_not_invent_structure_or_regime_availability():
    result = analyse_multi_timeframe(
        {"H1": candles(35, step=0.1)},
        ("H1",),
    )
    summary = result["intelligence_summary"]
    assert summary["coverage"]["trend"] == 1
    assert summary["coverage"]["structure"] == 0
    assert summary["coverage"]["regime"] == 0
    assert summary["structure_agreement"] == "unavailable"
    assert summary["regime_agreement"] == "unavailable"

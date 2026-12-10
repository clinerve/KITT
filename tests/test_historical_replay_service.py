from datetime import datetime, timedelta, timezone

from app.services import historical_replay


def fixture_rows(count=200):
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    return [
        {
            "timestamp": (start + timedelta(minutes=index)).isoformat(),
            "open": 1.1, "high": 1.2, "low": 1.0, "close": 1.15,
            "source": "fixture",
        }
        for index in range(count)
    ]


def test_manifest_service_uses_selected_source_and_dataset(monkeypatch):
    monkeypatch.setattr(
        historical_replay,
        "load_candles",
        lambda **kwargs: {"candles": fixture_rows(), "source": "fixture"},
    )
    result = historical_replay.get_historical_replay_manifest(
        "eurusd", "m1", "fixture", 1000, warmup_candles=20,
    )
    assert result["symbol"] == "EURUSD"
    assert result["source"] == "fixture"
    assert result["dataset"]["candle_count"] == 200


def test_step_service_returns_one_cursor_and_fingerprint(monkeypatch):
    monkeypatch.setattr(
        historical_replay,
        "load_candles",
        lambda **kwargs: {"candles": fixture_rows(), "source": "fixture"},
    )
    result = historical_replay.get_historical_replay_step(
        "EURUSD", "M1", "fixture", "validation", 130, 1000, 25,
    )
    assert result["cursor"] == 130
    assert result["current_candle"]["timestamp"] == fixture_rows()[130]["timestamp"]
    assert result["context_count"] == 25
    assert len(result["dataset_fingerprint"]) == 64
    assert result["future_data_exposed"] is False


def test_service_rejects_missing_data_source(monkeypatch):
    monkeypatch.setattr(
        historical_replay,
        "load_candles",
        lambda **kwargs: {"candles": fixture_rows(), "source": None},
    )
    try:
        historical_replay.get_historical_replay_manifest("EURUSD", "M1", None)
    except ValueError as exc:
        assert "source" in str(exc).lower()
    else:
        raise AssertionError("Missing data source was accepted.")

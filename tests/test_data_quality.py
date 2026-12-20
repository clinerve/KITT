from datetime import datetime, timedelta, timezone
import pytest
from app.services.data_quality import inspect_candles


def series(count=4):
    start = datetime.now(timezone.utc) - timedelta(minutes=count + 1)
    return [{"timestamp": (start + timedelta(minutes=i)).isoformat(), "open": 1.1, "high": 1.2, "low": 1.0, "close": 1.15, "volume": 10, "source": "test"} for i in range(count)]


def test_healthy_series_has_full_score():
    result = inspect_candles(series(), "M1")
    assert result["status"] == "healthy"
    assert result["quality_score"] == 100
    assert result["valid_ohlc_count"] == 4


def test_duplicate_timestamp_is_reported_and_penalised():
    rows = series()
    rows.append(dict(rows[-1]))
    result = inspect_candles(rows, "M1")
    assert result["duplicate_count"] == 1
    assert result["quality_score"] == 90
    assert result["status"] == "warning"


def test_gaps_and_mixed_sources_are_reported():
    rows = series()
    # Use a deterministic weekday session so this test does not depend on
    # whether CI happens to run during the FX weekend closure.
    start = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
    for index, row in enumerate(rows):
        row["timestamp"] = (start + timedelta(minutes=index - 10)).isoformat()
    for index in (2, 3):
        rows[index]["timestamp"] = (datetime.fromisoformat(rows[index]["timestamp"]) + timedelta(minutes=5)).isoformat()
    rows[3]["source"] = "other"
    result = inspect_candles(rows, "M1", check_staleness=False)
    assert result["possible_gap_count"] >= 1
    assert result["source_count"] == 2
    assert result["quality_score"] == 90


def test_invalid_ohlc_is_failed():
    rows = series()
    rows[1]["high"] = 0.9
    result = inspect_candles(rows, "M1")
    assert result["status"] == "failed"
    assert result["malformed_count"] == 1
    assert result["quality_score"] <= 75


def test_out_of_order_timestamps_are_not_silently_repaired():
    rows = series()
    rows[0], rows[1] = rows[1], rows[0]
    result = inspect_candles(rows, "M1")
    assert result["out_of_order"] is True
    assert result["status"] == "warning"


def test_non_object_row_is_reported_not_crashed():
    result = inspect_candles([None], "M1")
    assert result["status"] == "failed"
    assert result["malformed_count"] == 1


def test_future_timestamp_is_flagged():
    rows = series(2)
    rows[-1]["timestamp"] = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    result = inspect_candles(rows, "M1")
    assert result["future_timestamp_count"] == 1
    assert result["status"] == "warning"


def test_invalid_timeframe_and_threshold():
    assert inspect_candles(series(), "M2")["status"] == "invalid_timeframe"
    with pytest.raises(ValueError, match="positive integer"):
        inspect_candles(series(), "M1", stale_after_seconds=0)


def test_input_is_not_mutated():
    rows = series()
    before = [row.copy() for row in rows]
    inspect_candles(rows, "M1")
    assert rows == before



def test_staleness_can_be_excluded_from_integrity_assessment():
    rows = series()
    # Preserve one-minute continuity while moving the whole batch into the past.
    for row in rows:
        row["timestamp"] = (
            datetime.fromisoformat(row["timestamp"]) - timedelta(days=3)
        ).isoformat()
    result = inspect_candles(rows, "M1", check_staleness=False)
    assert result["status"] == "healthy"
    assert result["stale"] is False
    assert result["staleness_checked"] is False
    assert result["stale_threshold_seconds"] is None


def test_intraday_weekend_closure_is_not_reported_as_missing_candles():
    rows = []
    for stamp in (
        datetime(2026, 12, 4, 21, 59, tzinfo=timezone.utc),
        datetime(2026, 12, 6, 22, 0, tzinfo=timezone.utc),
        datetime(2026, 12, 6, 22, 1, tzinfo=timezone.utc),
    ):
        rows.append({
            "timestamp": stamp.isoformat(), "open": 1.1, "high": 1.2,
            "low": 1.0, "close": 1.15, "volume": 10,
        })
    result = inspect_candles(rows, "M1", check_staleness=False)
    assert result["possible_gap_count"] == 0
    assert result["status"] == "healthy"


def test_intraday_active_session_gap_is_still_reported():
    rows = [
        {
            "timestamp": stamp.isoformat(), "open": 1.1, "high": 1.2,
            "low": 1.0, "close": 1.15, "volume": 10,
        }
        for stamp in (
            datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc),
            datetime(2026, 12, 7, 10, 1, tzinfo=timezone.utc),
            datetime(2026, 12, 7, 10, 6, tzinfo=timezone.utc),
        )
    ]
    result = inspect_candles(rows, "M1", check_staleness=False)
    assert result["possible_gap_count"] == 1
    assert result["market_observations"][0]["type"] == "candle_time_discontinuity"
    assert result["status"] == "healthy"

def test_daily_weekend_closure_is_not_reported_as_missing_candles():
    rows = []
    # Thursday, Friday, then Monday: the weekend is a normal FX closure.
    for day in (datetime(2026, 12, 3, 22, tzinfo=timezone.utc),
                datetime(2026, 12, 4, 22, tzinfo=timezone.utc),
                datetime(2026, 12, 7, 22, tzinfo=timezone.utc)):
        rows.append({
            "timestamp": day.isoformat(), "open": 1.1, "high": 1.2,
            "low": 1.0, "close": 1.15, "volume": 10,
        })
    result = inspect_candles(rows, "D1", check_staleness=False)
    assert result["possible_gap_count"] == 0
    assert result["status"] == "healthy"


def test_daily_missing_weekday_is_still_reported_as_a_gap():
    rows = []
    for day in (datetime(2026, 12, 8, 22, tzinfo=timezone.utc),
                datetime(2026, 12, 10, 22, tzinfo=timezone.utc)):
        rows.append({
            "timestamp": day.isoformat(), "open": 1.1, "high": 1.2,
            "low": 1.0, "close": 1.15, "volume": 10,
        })
    result = inspect_candles(rows, "D1", check_staleness=False)
    assert result["possible_gap_count"] == 1
    assert result["market_observations"][0]["type"] == "candle_time_discontinuity"
    assert result["status"] == "healthy"


def test_time_discontinuity_does_not_reduce_integrity_score():
    rows = series()
    # Anchor to a weekday market session; weekend closures are not data gaps.
    start = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
    for index, row in enumerate(rows):
        row['timestamp'] = (start + timedelta(minutes=index - 10)).isoformat()
    for index in (2, 3):
        rows[index]['timestamp'] = (datetime.fromisoformat(rows[index]['timestamp']) + timedelta(minutes=5)).isoformat()
    result = inspect_candles(rows, 'M1', check_staleness=False)
    assert result['possible_gap_count'] == 1
    assert result['market_observations'][0]['type'] == 'candle_time_discontinuity'
    assert result['status'] == 'healthy'
    assert result['quality_score'] == 100

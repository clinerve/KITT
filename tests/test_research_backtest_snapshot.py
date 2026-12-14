
from contextlib import contextmanager

from app.services import backtest
from app.services import research_backtest


class FakeConnection:
    def __init__(self):
        self.statements = []

    def execute(self, query, parameters=()):
        self.statements.append((query, parameters))
        return self

    def fetchone(self):
        return None

    def fetchall(self):
        return []


def fake_connection_factory():
    connection = FakeConnection()

    @contextmanager
    def manager():
        yield connection

    return connection, manager


def sample_candles():
    return [
        {
            "timestamp": "2026-01-01T00:00:00+00:00",
            "open": 1.1000,
            "high": 1.1010,
            "low": 1.0990,
            "close": 1.1005,
            "volume": 100,
            "source": "unit-test",
        },
        {
            "timestamp": "2026-01-01T00:01:00+00:00",
            "open": 1.1005,
            "high": 1.1020,
            "low": 1.1000,
            "close": 1.1015,
            "volume": 120,
            "source": "unit-test",
        },
    ]


def test_backtest_uses_supplied_snapshot_without_reloading(monkeypatch):
    candles = sample_candles()
    captured = {}

    def fail_load(**kwargs):
        raise AssertionError(
            "The data source must not be loaded again."
        )

    def fake_engine(**kwargs):
        captured["candles"] = kwargs["candles"]
        captured["source"] = kwargs["source"]

        return {
            "backtest_id": "backtest-test",
            "engine_version": "test",
            "symbol": kwargs["symbol"],
            "timeframe": kwargs["timeframe"],
            "source": kwargs["source"],
            "status": "completed",
            "parameters": {},
            "metrics": {},
            "dataset": {
                "period_start": candles[0]["timestamp"],
                "period_end": candles[-1]["timestamp"],
            },
            "cost_assumptions": {},
            "created_at": "2026-01-01T00:00:00+00:00",
            "trades": [],
        }

    connection, manager = fake_connection_factory()

    monkeypatch.setattr(backtest, "load_candles", fail_load)
    monkeypatch.setattr(
        backtest,
        "run_historical_backtest",
        fake_engine,
    )
    monkeypatch.setattr(
        backtest,
        "get_connection",
        lambda: manager(),
    )

    backtest.execute_historical_backtest(
        symbol="EURUSD",
        timeframe="M1",
        source="unit-test",
        candle_snapshot=candles,
    )

    assert captured["candles"] == candles
    assert captured["source"] == "unit-test"
    assert len(connection.statements) == 1


def test_research_fingerprint_and_backtest_share_same_snapshot(
    monkeypatch,
):
    original_candles = sample_candles()
    captured = {}

    def fake_load(**kwargs):
        return {
            "candles": original_candles,
            "source": "unit-test",
            "available_sources": ["unit-test"],
        }

    def fake_backtest(**kwargs):
        captured["snapshot"] = kwargs["candle_snapshot"]
        captured["db_connection"] = kwargs["db_connection"]

        return {
            "backtest_id": "backtest-test",
            "dataset": {
                "period_start": original_candles[0]["timestamp"],
                "period_end": original_candles[-1]["timestamp"],
            },
            "parameters": {},
            "metrics": {"trade_count": 0},
            "trades": [],
        }

    connection, manager = fake_connection_factory()

    monkeypatch.setattr(
        research_backtest,
        "load_candles",
        fake_load,
    )
    monkeypatch.setattr(
        research_backtest,
        "execute_historical_backtest",
        fake_backtest,
    )
    monkeypatch.setattr(
        research_backtest,
        "get_connection",
        lambda: manager(),
    )

    result = research_backtest.run_research_backtest(
        symbol="EURUSD",
        timeframe="M1",
        source="unit-test",
        run_type="baseline",
        limit=500,
    )

    expected_fingerprint = research_backtest._fingerprint(
        captured["snapshot"],
        "EURUSD",
        "M1",
        "unit-test",
    )

    assert captured["snapshot"] == original_candles
    assert captured["snapshot"] is not original_candles
    assert captured["db_connection"] is connection
    assert result["dataset_fingerprint"] == expected_fingerprint
    assert len(connection.statements) == 1


def test_backtest_rejects_mixed_source_snapshot(monkeypatch):
    candles = sample_candles()
    candles[1]["source"] = "different-source"

    monkeypatch.setattr(
        backtest,
        "get_connection",
        lambda: None,
    )

    try:
        backtest.execute_historical_backtest(
            symbol="EURUSD",
            timeframe="M1",
            source="unit-test",
            candle_snapshot=candles,
        )
    except ValueError as error:
        assert "multiple data sources" in str(error)
    else:
        raise AssertionError("Mixed-source snapshot was accepted.")



def test_backtest_rejects_unsupported_timeframe_before_loading(monkeypatch):
    def fail_load(**kwargs):
        raise AssertionError("Unsupported timeframe must be rejected first.")

    monkeypatch.setattr(backtest, "load_candles", fail_load)
    try:
        backtest.execute_historical_backtest(
            symbol="EURUSD", timeframe="Q1", source="unit-test"
        )
    except ValueError as error:
        assert "Unsupported backtest timeframe" in str(error)
    else:
        raise AssertionError("Unsupported timeframe was accepted.")


def test_backtest_rejects_blank_resolved_source(monkeypatch):
    monkeypatch.setattr(
        backtest,
        "load_candles",
        lambda **kwargs: {
            "candles": sample_candles(),
            "source": "   ",
            "available_sources": ["   "],
        },
    )
    try:
        backtest.execute_historical_backtest(
            symbol="EURUSD", timeframe="M1", source="   "
        )
    except ValueError as error:
        assert "non-empty historical data source" in str(error)
    else:
        raise AssertionError("Blank source was accepted.")

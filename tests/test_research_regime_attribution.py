from datetime import datetime, timedelta, timezone

import pytest

from app.services.research_regime_attribution import attribute_trade_regimes


def make_candles(count=140):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = []
    price = 1.1
    for index in range(count):
        opening = price
        close = price + (0.00002 if index % 80 < 40 else -0.000015)
        rows.append({
            "timestamp": (start + timedelta(minutes=index)).isoformat(),
            "open": opening,
            "high": max(opening, close) + 0.00008,
            "low": min(opening, close) - 0.00008,
            "close": close,
        })
        price = close
    return rows


def test_regime_attribution_labels_trades_using_signal_timestamp():
    candles = make_candles()
    trades = [
        {"signal_timestamp": candles[100]["timestamp"], "net_pnl": 2.0},
        {"signal_timestamp": candles[110]["timestamp"], "net_pnl": -1.0},
    ]
    result = attribute_trade_regimes(candles, trades)
    assert result["classified_trades"] + result["unclassified_trades"] == 2
    assert result["classification_timing"] == "signal_candle_close"
    assert result["controls"]["future_candles_used_for_classification"] is False
    assert all("regime_at_signal" in trade for trade in trades)


def test_regime_attribution_rejects_signal_timestamp_outside_dataset():
    with pytest.raises(ValueError, match="not present"):
        attribute_trade_regimes(
            make_candles(),
            [{"signal_timestamp": "2099-01-01T00:00:00+00:00", "net_pnl": 1}],
        )


def test_regime_attribution_rejects_non_finite_trade_result():
    candles = make_candles()
    with pytest.raises(ValueError, match="finite"):
        attribute_trade_regimes(
            candles,
            [{"signal_timestamp": candles[100]["timestamp"], "net_pnl": float("nan")}],
        )


def test_regime_attribution_rejects_too_small_lookback():
    with pytest.raises(ValueError, match="lookback"):
        attribute_trade_regimes(make_candles(), [], lookback=20)


def test_regime_classifier_never_receives_candles_after_signal(monkeypatch):
    candles = make_candles()
    signal_index = 90
    observed = {}

    def classify(history):
        observed["last_timestamp"] = history[-1]["timestamp"]
        observed["count"] = len(history)
        return {"status": "ready", "regime": "trending", "volatility": "normal"}

    monkeypatch.setattr(
        "app.services.research_regime_attribution.analyse_market_regime",
        classify,
    )
    result = attribute_trade_regimes(
        candles,
        [{"signal_timestamp": candles[signal_index]["timestamp"], "net_pnl": 1.5}],
    )
    assert observed["last_timestamp"] == candles[signal_index]["timestamp"]
    assert observed["count"] == signal_index + 1
    assert result["classified_trades"] == 1

from app.services.historical_replay import evaluate_historical_partitions


def test_cost_stress_reports_explicit_multiplier_and_sensitivity(monkeypatch):
    from datetime import datetime, timedelta, timezone

    rows = []
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    price = 1.1
    for index in range(900):
        drift = 0.00003 if (index // 90) % 2 == 0 else -0.000025
        opening = price
        close = price + drift
        rows.append({
            "timestamp": (start + timedelta(minutes=index)).isoformat(),
            "open": opening,
            "high": max(opening, close) + 0.00008,
            "low": min(opening, close) - 0.00008,
            "close": close,
            "volume": 100,
            "source": "fixture",
        })
        price = close

    monkeypatch.setattr(
        "app.services.historical_replay._load",
        lambda *args: ("EURUSD", "M1", "fixture", rows),
    )
    report = evaluate_historical_partitions(
        "EURUSD", "M1", "fixture", limit=900
    )

    assert report["cost_assumptions"]["spread"] > 0
    assert report["cost_assumptions"]["slippage"] > 0
    assert report["evaluation_engine_version"] == "2.3.0"
    for partition in report["partitions"].values():
        if partition["status"] != "completed":
            continue
        stress = partition["robustness_assessment"]
        assert len(stress["scenarios"]) == 4
        assert stress["signals_held_constant"] is True
        assert stress["scenarios"][-1]["spread"] == round(
            report["cost_assumptions"]["spread"] * 2, 10
        )
        assert stress["scenarios"][-1]["slippage"] == round(
            report["cost_assumptions"]["slippage"] * 2, 10
        )
        assert stress["sensitivity"] in {
            "insufficient_sample",
            "negative_at_baseline",
            "turns_negative_under_stress",
            "non_negative_through_maximum_stress",
        }

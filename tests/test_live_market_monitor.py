from app.services import live_market_monitor


def test_live_scan_blocks_stale_market_data(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "stale",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not analyse stale data.")),
    )
    monkeypatch.setattr(
        live_market_monitor,
        "generate_setup",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not generate from stale data.")),
    )

    result = live_market_monitor.scan_live_market("EURUSD", "H1")

    assert result["status"] == "blocked"
    assert result["research"] is None
    assert result["setup"] is None
    assert result["execution_policy"]["broker_orders_enabled"] is False


def test_live_scan_blocks_unhealthy_provider(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "data_source": "unit-test-feed",from app.services import live_market_monitor


def test_live_scan_blocks_stale_market_data(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "stale",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not analyse stale data.")),
    )
    monkeypatch.setattr(
        live_market_monitor,
        "generate_setup",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not generate from stale data.")),
    )

    result = live_market_monitor.scan_live_market("EURUSD", "H1")

    assert result["status"] == "blocked"
    assert result["research"] is None
    assert result["setup"] is None
    assert result["execution_policy"]["broker_orders_enabled"] is False


def test_live_scan_blocks_unhealthy_provider(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "stale",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )

    result = live_market_monitor.scan_live_market("XAUUSD", "M15")

    assert result["status"] == "blocked"
    assert any("Provider status" in item for item in result["blockers"])


def test_live_scan_runs_research_and_setup_on_verified_feed(monkeypatch):
    calls = []
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "data_source": "unit-test-feed",from app.services import live_market_monitor


def test_live_scan_blocks_stale_market_data(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "stale",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not analyse stale data.")),
    )
    monkeypatch.setattr(
        live_market_monitor,
        "generate_setup",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not generate from stale data.")),
    )

    result = live_market_monitor.scan_live_market("EURUSD", "H1")

    assert result["status"] == "blocked"
    assert result["research"] is None
    assert result["setup"] is None
    assert result["execution_policy"]["broker_orders_enabled"] is False


def test_live_scan_blocks_unhealthy_provider(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "stale",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )

    result = live_market_monitor.scan_live_market("XAUUSD", "M15")

    assert result["status"] == "blocked"
    assert any("Provider status" in item for item in result["blockers"])


def test_live_scan_runs_research_and_setup_on_verified_feed(monkeypatch):
    calls = []
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: calls.append(("research", kwargs)) or {"status": "completed", "cycle_id": "cycle-1"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "generate_setup",
        lambda **kwargs: calls.append(("setup", kwargs)) or {"id": "setup-1", "status": "WAIT"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "get_market_data",
        lambda **kwargs: [{"timestamp": "2026-01-01T00:00:00+00:00", "open": 1.1, "high": 1.2, "low": 1.0, "close": 1.15, "is_closed": True}] * 120,
    )
    monkeypatch.setattr(
        live_market_monitor,
        "analyse_live_price_action",
        lambda candles, latest_bar_closed_verified=False: {"status": "ready", "levels": {"support": [], "resistance": []}, "recent_sweeps": []},
    )

    result = live_market_monitor.scan_live_market("EURUSD", "M5", 300)

    assert result["status"] == "completed"
    assert result["research"]["cycle_id"] == "cycle-1"
    assert result["setup"]["id"] == "setup-1"
    assert result["price_action"]["status"] == "ready"
    assert result["setup_assessment"]["status"] == "confirmed_research_only"
    assert result["setup_assessment"]["latest_bar_closed_verified"] is True
    assert result["setup_context"]["status"] == "no_candidate"
    assert result["setup_context"]["execution_enabled"] is False
    assert [item[0] for item in calls] == ["research", "setup"]
    assert result["execution_policy"]["automatic_position_opening"] is False


def test_live_scan_rejects_invalid_instrument_and_timeframe():
    import pytest

    with pytest.raises(ValueError):
        live_market_monitor.scan_live_market("GBPUSD", "H1")
    with pytest.raises(ValueError):
        live_market_monitor.scan_live_market("EURUSD", "M2")


def test_live_scan_blocks_when_no_explicitly_closed_candle_exists(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "data_source": "unit-test-feed",from app.services import live_market_monitor


def test_live_scan_blocks_stale_market_data(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "stale",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not analyse stale data.")),
    )
    monkeypatch.setattr(
        live_market_monitor,
        "generate_setup",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not generate from stale data.")),
    )

    result = live_market_monitor.scan_live_market("EURUSD", "H1")

    assert result["status"] == "blocked"
    assert result["research"] is None
    assert result["setup"] is None
    assert result["execution_policy"]["broker_orders_enabled"] is False


def test_live_scan_blocks_unhealthy_provider(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "stale",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )

    result = live_market_monitor.scan_live_market("XAUUSD", "M15")

    assert result["status"] == "blocked"
    assert any("Provider status" in item for item in result["blockers"])


def test_live_scan_runs_research_and_setup_on_verified_feed(monkeypatch):
    calls = []
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: calls.append(("research", kwargs)) or {"status": "completed", "cycle_id": "cycle-1"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "generate_setup",
        lambda **kwargs: calls.append(("setup", kwargs)) or {"id": "setup-1", "status": "WAIT"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "get_market_data",
        lambda **kwargs: [{"timestamp": "2026-01-01T00:00:00+00:00", "open": 1.1, "high": 1.2, "low": 1.0, "close": 1.15, "is_closed": True}] * 120,
    )
    monkeypatch.setattr(
        live_market_monitor,
        "analyse_live_price_action",
        lambda candles, latest_bar_closed_verified=False: {"status": "ready", "levels": {"support": [], "resistance": []}, "recent_sweeps": []},
    )

    result = live_market_monitor.scan_live_market("EURUSD", "M5", 300)

    assert result["status"] == "completed"
    assert result["research"]["cycle_id"] == "cycle-1"
    assert result["setup"]["id"] == "setup-1"
    assert result["price_action"]["status"] == "ready"
    assert result["setup_assessment"]["status"] == "confirmed_research_only"
    assert result["setup_assessment"]["latest_bar_closed_verified"] is True
    assert result["setup_context"]["status"] == "no_candidate"
    assert result["setup_context"]["execution_enabled"] is False
    assert [item[0] for item in calls] == ["research", "setup"]
    assert result["execution_policy"]["automatic_position_opening"] is False


def test_live_scan_rejects_invalid_instrument_and_timeframe():
    import pytest

    with pytest.raises(ValueError):
        live_market_monitor.scan_live_market("GBPUSD", "H1")
    with pytest.raises(ValueError):
        live_market_monitor.scan_live_market("EURUSD", "M2")


def test_live_scan_blocks_when_no_explicitly_closed_candle_exists(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": None,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not research unverified candles.")),
    )
    result = live_market_monitor.scan_live_market("EURUSD", "H1")
    assert result["status"] == "blocked"
    assert any("explicitly confirmed closed candle" in item for item in result["blockers"])


def test_live_scan_blocks_duplicate_candle_timestamps(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "data_source": "unit-test-feed",from app.services import live_market_monitor


def test_live_scan_blocks_stale_market_data(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "stale",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not analyse stale data.")),
    )
    monkeypatch.setattr(
        live_market_monitor,
        "generate_setup",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not generate from stale data.")),
    )

    result = live_market_monitor.scan_live_market("EURUSD", "H1")

    assert result["status"] == "blocked"
    assert result["research"] is None
    assert result["setup"] is None
    assert result["execution_policy"]["broker_orders_enabled"] is False


def test_live_scan_blocks_unhealthy_provider(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "stale",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )

    result = live_market_monitor.scan_live_market("XAUUSD", "M15")

    assert result["status"] == "blocked"
    assert any("Provider status" in item for item in result["blockers"])


def test_live_scan_runs_research_and_setup_on_verified_feed(monkeypatch):
    calls = []
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: calls.append(("research", kwargs)) or {"status": "completed", "cycle_id": "cycle-1"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "generate_setup",
        lambda **kwargs: calls.append(("setup", kwargs)) or {"id": "setup-1", "status": "WAIT"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "get_market_data",
        lambda **kwargs: [{"timestamp": "2026-01-01T00:00:00+00:00", "open": 1.1, "high": 1.2, "low": 1.0, "close": 1.15, "is_closed": True}] * 120,
    )
    monkeypatch.setattr(
        live_market_monitor,
        "analyse_live_price_action",
        lambda candles, latest_bar_closed_verified=False: {"status": "ready", "levels": {"support": [], "resistance": []}, "recent_sweeps": []},
    )

    result = live_market_monitor.scan_live_market("EURUSD", "M5", 300)

    assert result["status"] == "completed"
    assert result["research"]["cycle_id"] == "cycle-1"
    assert result["setup"]["id"] == "setup-1"
    assert result["price_action"]["status"] == "ready"
    assert result["setup_assessment"]["status"] == "confirmed_research_only"
    assert result["setup_assessment"]["latest_bar_closed_verified"] is True
    assert result["setup_context"]["status"] == "no_candidate"
    assert result["setup_context"]["execution_enabled"] is False
    assert [item[0] for item in calls] == ["research", "setup"]
    assert result["execution_policy"]["automatic_position_opening"] is False


def test_live_scan_rejects_invalid_instrument_and_timeframe():
    import pytest

    with pytest.raises(ValueError):
        live_market_monitor.scan_live_market("GBPUSD", "H1")
    with pytest.raises(ValueError):
        live_market_monitor.scan_live_market("EURUSD", "M2")


def test_live_scan_blocks_when_no_explicitly_closed_candle_exists(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": None,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not research unverified candles.")),
    )
    result = live_market_monitor.scan_live_market("EURUSD", "H1")
    assert result["status"] == "blocked"
    assert any("explicitly confirmed closed candle" in item for item in result["blockers"])


def test_live_scan_blocks_duplicate_candle_timestamps(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {
                "status": "warning", "errors": [], "warnings": [],
                "duplicate_count": 1, "out_of_order": False,
                "possible_gap_count": 0, "future_timestamp_count": 0,
                "stale": False,
            },
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Duplicate data must block research.")),
    )

    result = live_market_monitor.scan_live_market("EURUSD", "M5")

    assert result["status"] == "blocked"
    assert any("Duplicate candle timestamps" in item for item in result["blockers"])


def test_live_scan_blocks_candle_gaps_and_future_timestamps(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "data_source": "unit-test-feed",from app.services import live_market_monitor


def test_live_scan_blocks_stale_market_data(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "stale",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not analyse stale data.")),
    )
    monkeypatch.setattr(
        live_market_monitor,
        "generate_setup",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not generate from stale data.")),
    )

    result = live_market_monitor.scan_live_market("EURUSD", "H1")

    assert result["status"] == "blocked"
    assert result["research"] is None
    assert result["setup"] is None
    assert result["execution_policy"]["broker_orders_enabled"] is False


def test_live_scan_blocks_unhealthy_provider(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "stale",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )

    result = live_market_monitor.scan_live_market("XAUUSD", "M15")

    assert result["status"] == "blocked"
    assert any("Provider status" in item for item in result["blockers"])


def test_live_scan_runs_research_and_setup_on_verified_feed(monkeypatch):
    calls = []
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: calls.append(("research", kwargs)) or {"status": "completed", "cycle_id": "cycle-1"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "generate_setup",
        lambda **kwargs: calls.append(("setup", kwargs)) or {"id": "setup-1", "status": "WAIT"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "get_market_data",
        lambda **kwargs: [{"timestamp": "2026-01-01T00:00:00+00:00", "open": 1.1, "high": 1.2, "low": 1.0, "close": 1.15, "is_closed": True}] * 120,
    )
    monkeypatch.setattr(
        live_market_monitor,
        "analyse_live_price_action",
        lambda candles, latest_bar_closed_verified=False: {"status": "ready", "levels": {"support": [], "resistance": []}, "recent_sweeps": []},
    )

    result = live_market_monitor.scan_live_market("EURUSD", "M5", 300)

    assert result["status"] == "completed"
    assert result["research"]["cycle_id"] == "cycle-1"
    assert result["setup"]["id"] == "setup-1"
    assert result["price_action"]["status"] == "ready"
    assert result["setup_assessment"]["status"] == "confirmed_research_only"
    assert result["setup_assessment"]["latest_bar_closed_verified"] is True
    assert result["setup_context"]["status"] == "no_candidate"
    assert result["setup_context"]["execution_enabled"] is False
    assert [item[0] for item in calls] == ["research", "setup"]
    assert result["execution_policy"]["automatic_position_opening"] is False


def test_live_scan_rejects_invalid_instrument_and_timeframe():
    import pytest

    with pytest.raises(ValueError):
        live_market_monitor.scan_live_market("GBPUSD", "H1")
    with pytest.raises(ValueError):
        live_market_monitor.scan_live_market("EURUSD", "M2")


def test_live_scan_blocks_when_no_explicitly_closed_candle_exists(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": None,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not research unverified candles.")),
    )
    result = live_market_monitor.scan_live_market("EURUSD", "H1")
    assert result["status"] == "blocked"
    assert any("explicitly confirmed closed candle" in item for item in result["blockers"])


def test_live_scan_blocks_duplicate_candle_timestamps(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {
                "status": "warning", "errors": [], "warnings": [],
                "duplicate_count": 1, "out_of_order": False,
                "possible_gap_count": 0, "future_timestamp_count": 0,
                "stale": False,
            },
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Duplicate data must block research.")),
    )

    result = live_market_monitor.scan_live_market("EURUSD", "M5")

    assert result["status"] == "blocked"
    assert any("Duplicate candle timestamps" in item for item in result["blockers"])


def test_live_scan_blocks_candle_gaps_and_future_timestamps(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {
                "status": "warning", "errors": [], "warnings": [],
                "duplicate_count": 0, "out_of_order": False,
                "possible_gap_count": 2, "future_timestamp_count": 1,
                "stale": False,
            },
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Invalid time series must block research.")),
    )

    result = live_market_monitor.scan_live_market("XAUUSD", "M15")

    assert result["status"] == "blocked"
    assert any("candle gaps" in item for item in result["blockers"])
    assert any("Future-dated" in item for item in result["blockers"])



def test_live_scan_pins_all_stages_to_selected_mt5_account(monkeypatch):
    calls = []
    source = "mt5_bridge:exness:123456"

    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",from app.services import live_market_monitor


def test_live_scan_blocks_stale_market_data(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "stale",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not analyse stale data.")),
    )
    monkeypatch.setattr(
        live_market_monitor,
        "generate_setup",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not generate from stale data.")),
    )

    result = live_market_monitor.scan_live_market("EURUSD", "H1")

    assert result["status"] == "blocked"
    assert result["research"] is None
    assert result["setup"] is None
    assert result["execution_policy"]["broker_orders_enabled"] is False


def test_live_scan_blocks_unhealthy_provider(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "stale",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )

    result = live_market_monitor.scan_live_market("XAUUSD", "M15")

    assert result["status"] == "blocked"
    assert any("Provider status" in item for item in result["blockers"])


def test_live_scan_runs_research_and_setup_on_verified_feed(monkeypatch):
    calls = []
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: calls.append(("research", kwargs)) or {"status": "completed", "cycle_id": "cycle-1"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "generate_setup",
        lambda **kwargs: calls.append(("setup", kwargs)) or {"id": "setup-1", "status": "WAIT"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "get_market_data",
        lambda **kwargs: [{"timestamp": "2026-01-01T00:00:00+00:00", "open": 1.1, "high": 1.2, "low": 1.0, "close": 1.15, "is_closed": True}] * 120,
    )
    monkeypatch.setattr(
        live_market_monitor,
        "analyse_live_price_action",
        lambda candles, latest_bar_closed_verified=False: {"status": "ready", "levels": {"support": [], "resistance": []}, "recent_sweeps": []},
    )

    result = live_market_monitor.scan_live_market("EURUSD", "M5", 300)

    assert result["status"] == "completed"
    assert result["research"]["cycle_id"] == "cycle-1"
    assert result["setup"]["id"] == "setup-1"
    assert result["price_action"]["status"] == "ready"
    assert result["setup_assessment"]["status"] == "confirmed_research_only"
    assert result["setup_assessment"]["latest_bar_closed_verified"] is True
    assert result["setup_context"]["status"] == "no_candidate"
    assert result["setup_context"]["execution_enabled"] is False
    assert [item[0] for item in calls] == ["research", "setup"]
    assert result["execution_policy"]["automatic_position_opening"] is False


def test_live_scan_rejects_invalid_instrument_and_timeframe():
    import pytest

    with pytest.raises(ValueError):
        live_market_monitor.scan_live_market("GBPUSD", "H1")
    with pytest.raises(ValueError):
        live_market_monitor.scan_live_market("EURUSD", "M2")


def test_live_scan_blocks_when_no_explicitly_closed_candle_exists(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": None,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not research unverified candles.")),
    )
    result = live_market_monitor.scan_live_market("EURUSD", "H1")
    assert result["status"] == "blocked"
    assert any("explicitly confirmed closed candle" in item for item in result["blockers"])


def test_live_scan_blocks_duplicate_candle_timestamps(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {
                "status": "warning", "errors": [], "warnings": [],
                "duplicate_count": 1, "out_of_order": False,
                "possible_gap_count": 0, "future_timestamp_count": 0,
                "stale": False,
            },
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Duplicate data must block research.")),
    )

    result = live_market_monitor.scan_live_market("EURUSD", "M5")

    assert result["status"] == "blocked"
    assert any("Duplicate candle timestamps" in item for item in result["blockers"])


def test_live_scan_blocks_candle_gaps_and_future_timestamps(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {
                "status": "warning", "errors": [], "warnings": [],
                "duplicate_count": 0, "out_of_order": False,
                "possible_gap_count": 2, "future_timestamp_count": 1,
                "stale": False,
            },
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Invalid time series must block research.")),
    )

    result = live_market_monitor.scan_live_market("XAUUSD", "M15")

    assert result["status"] == "blocked"
    assert any("candle gaps" in item for item in result["blockers"])
    assert any("Future-dated" in item for item in result["blockers"])



def test_live_scan_pins_all_stages_to_selected_mt5_account(monkeypatch):
    calls = []
    source = "mt5_bridge:exness:123456"

    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": [], "source_count": 1},
            "data_source": source,
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: calls.append(("research", kwargs)) or {"status": "completed"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "generate_setup",
        lambda *args, **kwargs: calls.append(("setup", kwargs)) or {"status": "WAIT"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "get_market_data",
        lambda **kwargs: calls.append(("candles", kwargs)) or [
            {"timestamp": "2026-01-01T00:00:00+00:00", "open": 1.1,
             "high": 1.2, "low": 1.0, "close": 1.15, "is_closed": True}
        ] * 120,
    )
    monkeypatch.setattr(
        live_market_monitor,
        "analyse_live_price_action",
        lambda *args, **kwargs: {"status": "ready"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "assess_setup_context",
        lambda *args, **kwargs: {"status": "no_candidate", "execution_enabled": False},
    )

    result = live_market_monitor.scan_live_market("EURUSD", "H1", source=source)

    assert result["source"] == source
    assert calls[0][1]["source"] == source
    assert calls[1][1]["source"] == source
    assert calls[2][1]["source"] == source


def test_live_scan_blocks_mixed_sources_without_explicit_selection(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "data_source": "unit-test-feed",from app.services import live_market_monitor


def test_live_scan_blocks_stale_market_data(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "stale",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not analyse stale data.")),
    )
    monkeypatch.setattr(
        live_market_monitor,
        "generate_setup",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not generate from stale data.")),
    )

    result = live_market_monitor.scan_live_market("EURUSD", "H1")

    assert result["status"] == "blocked"
    assert result["research"] is None
    assert result["setup"] is None
    assert result["execution_policy"]["broker_orders_enabled"] is False


def test_live_scan_blocks_unhealthy_provider(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "stale",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )

    result = live_market_monitor.scan_live_market("XAUUSD", "M15")

    assert result["status"] == "blocked"
    assert any("Provider status" in item for item in result["blockers"])


def test_live_scan_runs_research_and_setup_on_verified_feed(monkeypatch):
    calls = []
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: calls.append(("research", kwargs)) or {"status": "completed", "cycle_id": "cycle-1"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "generate_setup",
        lambda **kwargs: calls.append(("setup", kwargs)) or {"id": "setup-1", "status": "WAIT"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "get_market_data",
        lambda **kwargs: [{"timestamp": "2026-01-01T00:00:00+00:00", "open": 1.1, "high": 1.2, "low": 1.0, "close": 1.15, "is_closed": True}] * 120,
    )
    monkeypatch.setattr(
        live_market_monitor,
        "analyse_live_price_action",
        lambda candles, latest_bar_closed_verified=False: {"status": "ready", "levels": {"support": [], "resistance": []}, "recent_sweeps": []},
    )

    result = live_market_monitor.scan_live_market("EURUSD", "M5", 300)

    assert result["status"] == "completed"
    assert result["research"]["cycle_id"] == "cycle-1"
    assert result["setup"]["id"] == "setup-1"
    assert result["price_action"]["status"] == "ready"
    assert result["setup_assessment"]["status"] == "confirmed_research_only"
    assert result["setup_assessment"]["latest_bar_closed_verified"] is True
    assert result["setup_context"]["status"] == "no_candidate"
    assert result["setup_context"]["execution_enabled"] is False
    assert [item[0] for item in calls] == ["research", "setup"]
    assert result["execution_policy"]["automatic_position_opening"] is False


def test_live_scan_rejects_invalid_instrument_and_timeframe():
    import pytest

    with pytest.raises(ValueError):
        live_market_monitor.scan_live_market("GBPUSD", "H1")
    with pytest.raises(ValueError):
        live_market_monitor.scan_live_market("EURUSD", "M2")


def test_live_scan_blocks_when_no_explicitly_closed_candle_exists(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": None,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not research unverified candles.")),
    )
    result = live_market_monitor.scan_live_market("EURUSD", "H1")
    assert result["status"] == "blocked"
    assert any("explicitly confirmed closed candle" in item for item in result["blockers"])


def test_live_scan_blocks_duplicate_candle_timestamps(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {
                "status": "warning", "errors": [], "warnings": [],
                "duplicate_count": 1, "out_of_order": False,
                "possible_gap_count": 0, "future_timestamp_count": 0,
                "stale": False,
            },
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Duplicate data must block research.")),
    )

    result = live_market_monitor.scan_live_market("EURUSD", "M5")

    assert result["status"] == "blocked"
    assert any("Duplicate candle timestamps" in item for item in result["blockers"])


def test_live_scan_blocks_candle_gaps_and_future_timestamps(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {
                "status": "warning", "errors": [], "warnings": [],
                "duplicate_count": 0, "out_of_order": False,
                "possible_gap_count": 2, "future_timestamp_count": 1,
                "stale": False,
            },
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Invalid time series must block research.")),
    )

    result = live_market_monitor.scan_live_market("XAUUSD", "M15")

    assert result["status"] == "blocked"
    assert any("candle gaps" in item for item in result["blockers"])
    assert any("Future-dated" in item for item in result["blockers"])



def test_live_scan_pins_all_stages_to_selected_mt5_account(monkeypatch):
    calls = []
    source = "mt5_bridge:exness:123456"

    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": [], "source_count": 1},
            "data_source": source,
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: calls.append(("research", kwargs)) or {"status": "completed"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "generate_setup",
        lambda *args, **kwargs: calls.append(("setup", kwargs)) or {"status": "WAIT"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "get_market_data",
        lambda **kwargs: calls.append(("candles", kwargs)) or [
            {"timestamp": "2026-01-01T00:00:00+00:00", "open": 1.1,
             "high": 1.2, "low": 1.0, "close": 1.15, "is_closed": True}
        ] * 120,
    )
    monkeypatch.setattr(
        live_market_monitor,
        "analyse_live_price_action",
        lambda *args, **kwargs: {"status": "ready"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "assess_setup_context",
        lambda *args, **kwargs: {"status": "no_candidate", "execution_enabled": False},
    )

    result = live_market_monitor.scan_live_market("EURUSD", "H1", source=source)

    assert result["source"] == source
    assert calls[0][1]["source"] == source
    assert calls[1][1]["source"] == source
    assert calls[2][1]["source"] == source


def test_live_scan_blocks_mixed_sources_without_explicit_selection(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {
                "status": "warning", "errors": [], "warnings": [],
                "source_count": 2, "duplicate_count": 0,
                "out_of_order": False, "possible_gap_count": 0,
                "future_timestamp_count": 0, "stale": False,
            },
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Mixed-source data must not be researched.")),
    )

    result = live_market_monitor.scan_live_market("EURUSD", "H1")

    assert result["status"] == "blocked"
    assert any("Multiple market-data sources" in item for item in result["blockers"])



def test_live_scan_pins_all_stages_to_selected_mt5_account(monkeypatch):
    calls = []
    source = "mt5_bridge:exness:123456"

    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",from app.services import live_market_monitor


def test_live_scan_blocks_stale_market_data(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "stale",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not analyse stale data.")),
    )
    monkeypatch.setattr(
        live_market_monitor,
        "generate_setup",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not generate from stale data.")),
    )

    result = live_market_monitor.scan_live_market("EURUSD", "H1")

    assert result["status"] == "blocked"
    assert result["research"] is None
    assert result["setup"] is None
    assert result["execution_policy"]["broker_orders_enabled"] is False


def test_live_scan_blocks_unhealthy_provider(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "stale",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )

    result = live_market_monitor.scan_live_market("XAUUSD", "M15")

    assert result["status"] == "blocked"
    assert any("Provider status" in item for item in result["blockers"])


def test_live_scan_runs_research_and_setup_on_verified_feed(monkeypatch):
    calls = []
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: calls.append(("research", kwargs)) or {"status": "completed", "cycle_id": "cycle-1"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "generate_setup",
        lambda **kwargs: calls.append(("setup", kwargs)) or {"id": "setup-1", "status": "WAIT"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "get_market_data",
        lambda **kwargs: [{"timestamp": "2026-01-01T00:00:00+00:00", "open": 1.1, "high": 1.2, "low": 1.0, "close": 1.15, "is_closed": True}] * 120,
    )
    monkeypatch.setattr(
        live_market_monitor,
        "analyse_live_price_action",
        lambda candles, latest_bar_closed_verified=False: {"status": "ready", "levels": {"support": [], "resistance": []}, "recent_sweeps": []},
    )

    result = live_market_monitor.scan_live_market("EURUSD", "M5", 300)

    assert result["status"] == "completed"
    assert result["research"]["cycle_id"] == "cycle-1"
    assert result["setup"]["id"] == "setup-1"
    assert result["price_action"]["status"] == "ready"
    assert result["setup_assessment"]["status"] == "confirmed_research_only"
    assert result["setup_assessment"]["latest_bar_closed_verified"] is True
    assert result["setup_context"]["status"] == "no_candidate"
    assert result["setup_context"]["execution_enabled"] is False
    assert [item[0] for item in calls] == ["research", "setup"]
    assert result["execution_policy"]["automatic_position_opening"] is False


def test_live_scan_rejects_invalid_instrument_and_timeframe():
    import pytest

    with pytest.raises(ValueError):
        live_market_monitor.scan_live_market("GBPUSD", "H1")
    with pytest.raises(ValueError):
        live_market_monitor.scan_live_market("EURUSD", "M2")


def test_live_scan_blocks_when_no_explicitly_closed_candle_exists(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": None,
            "quality": {"status": "healthy", "errors": [], "warnings": []},
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Must not research unverified candles.")),
    )
    result = live_market_monitor.scan_live_market("EURUSD", "H1")
    assert result["status"] == "blocked"
    assert any("explicitly confirmed closed candle" in item for item in result["blockers"])


def test_live_scan_blocks_duplicate_candle_timestamps(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {
                "status": "warning", "errors": [], "warnings": [],
                "duplicate_count": 1, "out_of_order": False,
                "possible_gap_count": 0, "future_timestamp_count": 0,
                "stale": False,
            },
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Duplicate data must block research.")),
    )

    result = live_market_monitor.scan_live_market("EURUSD", "M5")

    assert result["status"] == "blocked"
    assert any("Duplicate candle timestamps" in item for item in result["blockers"])


def test_live_scan_blocks_candle_gaps_and_future_timestamps(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {
                "status": "warning", "errors": [], "warnings": [],
                "duplicate_count": 0, "out_of_order": False,
                "possible_gap_count": 2, "future_timestamp_count": 1,
                "stale": False,
            },
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Invalid time series must block research.")),
    )

    result = live_market_monitor.scan_live_market("XAUUSD", "M15")

    assert result["status"] == "blocked"
    assert any("candle gaps" in item for item in result["blockers"])
    assert any("Future-dated" in item for item in result["blockers"])



def test_live_scan_pins_all_stages_to_selected_mt5_account(monkeypatch):
    calls = []
    source = "mt5_bridge:exness:123456"

    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": [], "source_count": 1},
            "data_source": source,
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: calls.append(("research", kwargs)) or {"status": "completed"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "generate_setup",
        lambda *args, **kwargs: calls.append(("setup", kwargs)) or {"status": "WAIT"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "get_market_data",
        lambda **kwargs: calls.append(("candles", kwargs)) or [
            {"timestamp": "2026-01-01T00:00:00+00:00", "open": 1.1,
             "high": 1.2, "low": 1.0, "close": 1.15, "is_closed": True}
        ] * 120,
    )
    monkeypatch.setattr(
        live_market_monitor,
        "analyse_live_price_action",
        lambda *args, **kwargs: {"status": "ready"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "assess_setup_context",
        lambda *args, **kwargs: {"status": "no_candidate", "execution_enabled": False},
    )

    result = live_market_monitor.scan_live_market("EURUSD", "H1", source=source)

    assert result["source"] == source
    assert calls[0][1]["source"] == source
    assert calls[1][1]["source"] == source
    assert calls[2][1]["source"] == source


def test_live_scan_blocks_mixed_sources_without_explicit_selection(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {
                "status": "warning", "errors": [], "warnings": [],
                "source_count": 2, "duplicate_count": 0,
                "out_of_order": False, "possible_gap_count": 0,
                "future_timestamp_count": 0, "stale": False,
            },
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Mixed-source data must not be researched.")),
    )

    result = live_market_monitor.scan_live_market("EURUSD", "H1")

    assert result["status"] == "blocked"
    assert any("Multiple market-data sources" in item for item in result["blockers"])



def test_live_scan_pins_all_stages_to_selected_mt5_account(monkeypatch):
    calls = []
    source = "mt5_bridge:exness:123456"

    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "quality": {"status": "healthy", "errors": [], "warnings": [], "source_count": 1},
            "data_source": source,
        },
    )
    monkeypatch.setattr(
        live_market_monitor,
        "run_research_cycle",
        lambda **kwargs: calls.append(("research", kwargs)) or {"status": "completed"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "generate_setup",
        lambda *args, **kwargs: calls.append(("setup", kwargs)) or {"status": "WAIT"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "get_market_data",
        lambda **kwargs: calls.append(("candles", kwargs)) or [
            {"timestamp": "2026-01-01T00:00:00+00:00", "open": 1.1,
             "high": 1.2, "low": 1.0, "close": 1.15, "is_closed": True}
        ] * 120,
    )
    monkeypatch.setattr(
        live_market_monitor,
        "analyse_live_price_action",
        lambda *args, **kwargs: {"status": "ready"},
    )
    monkeypatch.setattr(
        live_market_monitor,
        "assess_setup_context",
        lambda *args, **kwargs: {"status": "no_candidate", "execution_enabled": False},
    )

    result = live_market_monitor.scan_live_market("EURUSD", "H1", source=source)

    assert result["source"] == source
    assert calls[0][1]["source"] == source
    assert calls[1][1]["source"] == source
    assert calls[2][1]["source"] == source


def test_live_scan_blocks_mixed_sources_without_explicit_selection(monkeypatch):
    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "data_source": "unit-test-feed",



def test_live_scan_reuses_completed_result_for_same_closed_candle(monkeypatch, tmp_path):
    from app.db import database

    monkeypatch.setattr(database, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "kitt.db")

    source = "mt5_bridge:exness:account-77"
    candle_timestamp = "2026-12-10T12:00:00+00:00"
    calls = []

    monkeypatch.setattr(
        live_market_monitor,
        "build_market_snapshot",
        lambda *args, **kwargs: {
            "snapshot_status": "available",
            "provider_status": "healthy",
            "latest_candle_is_closed": True,
            "latest_candle": {"timestamp": candle_timestamp, "is_closed": True},
            "data_source": source,
            "quality": {
                "status": "healthy", "errors": [], "warnings": [],
                "source_count": 1, "duplicate_count": 0,
                "out_of_order": False, "possible_gap_count": 0,
                "future_timestamp_count": 0, "stale": False,
            },
        },
    )
    monkeypatch.setattr(
        live_market_monitor, "run_research_cycle",
        lambda **kwargs: calls.append("research") or {"status": "completed", "cycle_id": "cycle-dedup"},
    )
    monkeypatch.setattr(
        live_market_monitor, "generate_setup",
        lambda *args, **kwargs: calls.append("setup") or {"id": "setup-dedup", "status": "WAIT"},
    )
    monkeypatch.setattr(
        live_market_monitor, "get_market_data",
        lambda **kwargs: calls.append("candles") or [
            {"timestamp": candle_timestamp, "open": 1.1, "high": 1.2,
             "low": 1.0, "close": 1.15, "is_closed": True}
        ] * 120,
    )
    monkeypatch.setattr(
        live_market_monitor, "analyse_live_price_action",
        lambda *args, **kwargs: {"status": "ready"},
    )
    monkeypatch.setattr(
        live_market_monitor, "assess_setup_context",
        lambda *args, **kwargs: {"status": "no_candidate", "execution_enabled": False},
    )

    first = live_market_monitor.scan_live_market("EURUSD", "H1", source=source)
    second = live_market_monitor.scan_live_market("EURUSD", "H1", source=source)

    assert first["status"] == "completed"
    assert first["scan"]["candle_timestamp"] == candle_timestamp
    assert second["status"] == "already_processed"
    assert second["deduplicated"] is True
    assert second["original_result"]["scan"]["scan_id"] == first["scan"]["scan_id"]
    assert calls == ["research", "setup", "candles"]

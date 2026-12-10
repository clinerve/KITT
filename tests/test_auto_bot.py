from app.services.auto_bot import (
    DEFAULT_CONFIG,
    get_auto_bot_config,
    initialise_auto_bot,
    update_auto_bot_config,
    start_session,
    stop_session,
    get_active_session,
)


def test_auto_bot_defaults_to_disabled_monitor_only():
    initialise_auto_bot()
    config = get_auto_bot_config()
    assert config["enabled"] is False
    assert config["mode"] == "MONITOR_ONLY"


def test_auto_bot_rejects_non_monitor_only_mode():
    try:
        update_auto_bot_config({"mode": "AUTONOMOUS_DEMO"})
    except ValueError as exc:
        assert "MONITOR_ONLY" in str(exc)
    else:
        raise AssertionError("Unsafe mode should be rejected.")


def test_auto_bot_session_start_and_stop():
    initialise_auto_bot()
    started = start_session("QUICK_TRADING")
    assert started is not None
    assert started["status"] == "RUNNING"
    stopped = stop_session("test complete")
    assert stopped is None
    assert get_active_session() is None

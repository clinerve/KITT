import pytest

from app.live import execution_commands


def test_broker_command_gate_is_hard_disabled_during_validation():
    assert execution_commands.BROKER_COMMANDS_ENABLED is False

    with pytest.raises(ValueError, match="disabled during KITT validation"):
        execution_commands._require_broker_commands_enabled()


def test_quick_entry_queue_is_blocked_before_broker_or_database_access():
    with pytest.raises(ValueError, match="disabled during KITT validation"):
        execution_commands.queue_quick_session_entry("default", "session-1", "signal-1")


def test_position_management_queue_is_blocked_before_broker_or_database_access():
    with pytest.raises(ValueError, match="disabled during KITT validation"):
        execution_commands.queue_demo_position_management(
            "default", action="CLOSE", position_ticket="123"
        )


def test_long_entry_queue_is_blocked_before_broker_or_database_access():
    with pytest.raises(ValueError, match="disabled during KITT validation"):
        execution_commands.queue_long_trading_entry("default", "long-account", "signal-1")


def test_mt5_command_poll_returns_empty_without_leasing_commands():
    result = execution_commands.poll_demo_execution_commands(
        "default", terminal_id="terminal-123", limit=1
    )

    assert result["status"] == "blocked"
    assert result["commands"] == []
    assert result["count"] == 0
    assert result["order_submission_enabled"] is False
    assert result["position_management_enabled"] is False
    assert result["execution_blocker"] == "BROKER_COMMANDS_DISABLED_DURING_VALIDATION"


def test_mt5_command_poll_still_validates_request_shape():
    with pytest.raises(ValueError, match="stable terminal instance ID"):
        execution_commands.poll_demo_execution_commands(
            "default", terminal_id="", limit=1
        )
    with pytest.raises(ValueError, match="poll limit"):
        execution_commands.poll_demo_execution_commands(
            "default", terminal_id="terminal-123", limit=0
        )

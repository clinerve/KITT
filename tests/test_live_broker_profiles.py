import pytest

from app.db.database import get_connection
from app.live import bridge as bridge_module
from app.live.accounts import (
    bind_profile_broker,
    get_profile_broker,
    initialise_broker_profile_schema,
    list_broker_options,
    unbind_profile_broker,
)


@pytest.fixture(autouse=True)
def clean_profile_rows():
    initialise_broker_profile_schema()
    with get_connection() as db:
        db.execute("DELETE FROM live_broker_profiles")
    yield
    with get_connection() as db:
        db.execute("DELETE FROM live_broker_profiles")


def test_only_exness_and_headway_are_selectable():
    assert [x["id"] for x in list_broker_options()["brokers"]] == ["EXNESS", "HEADWAY"]


@pytest.mark.parametrize("broker", ["EXNESS", "HEADWAY"])
def test_profile_can_bind_one_supported_broker_account(broker):
    result = bind_profile_broker("profile-a", broker, "account-123")
    assert result["broker"] == broker
    assert result["account_id"] == "account-123"
    assert result["connection_status"] == "NOT_CONNECTED"
    assert result["connected"] is False
    assert result["order_submission_enabled"] is False


def test_second_account_is_rejected_without_explicit_replacement():
    bind_profile_broker("profile-a", "HEADWAY", "account-123")
    with pytest.raises(ValueError, match="already has one broker account"):
        bind_profile_broker("profile-a", "EXNESS", "account-456")


def test_explicit_replacement_keeps_exactly_one_account():
    bind_profile_broker("profile-a", "HEADWAY", "account-123")
    result = bind_profile_broker(
        "profile-a", "EXNESS", "account-456", replace_existing=True
    )
    assert result["broker"] == "EXNESS"
    assert result["account_id"] == "account-456"
    with get_connection() as db:
        count = db.execute(
            "SELECT COUNT(*) FROM live_broker_profiles WHERE profile_id = ?",
            ("profile-a",),
        ).fetchone()[0]
    assert count == 1


def test_profiles_are_isolated_from_each_other():
    bind_profile_broker("profile-a", "HEADWAY", "headway-1")
    bind_profile_broker("profile-b", "EXNESS", "exness-2")
    assert get_profile_broker("profile-a")["broker"] == "HEADWAY"
    assert get_profile_broker("profile-b")["broker"] == "EXNESS"


def test_unbind_removes_only_selected_profile(monkeypatch):
    bind_profile_broker(
        "profile-a", "HEADWAY", "headway-1", server_name="Headway-Demo",
        terminal_id="terminal-instance-profile-a",
    )
    bind_profile_broker("profile-b", "EXNESS", "exness-2")
    monkeypatch.setattr(bridge_module, "get_bridge_status", lambda profile_id: {
        "status": "CONNECTED", "connected": True, "authenticated": True,
        "broker": "HEADWAY", "account_id": "headway-1",
        "server": "Headway-Demo", "terminal_id": "terminal-instance-profile-a",
        "account_snapshot_usable": True, "positions": [],
        "positions_snapshot_present": True, "positions_truncated": False,
        "trading_allowed": False,
    })
    result = unbind_profile_broker("profile-a")
    assert result["broker"] is None
    assert get_profile_broker("profile-b")["broker"] == "EXNESS"


def test_invalid_broker_is_rejected():
    with pytest.raises(ValueError, match="EXNESS or HEADWAY"):
        bind_profile_broker("profile-a", "DERIV", "account-1")

from datetime import datetime, timezone
import uuid

import pytest

from app.services import quick_session_ownership as ownership

@pytest.fixture(autouse=True)
def enable_command_queue_for_ownership_lifecycle_tests(monkeypatch):
    from app.live import execution_commands
    monkeypatch.setattr(execution_commands, "BROKER_COMMANDS_ENABLED", True)
    monkeypatch.setattr(ownership, "BROKER_COMMANDS_ENABLED", True)



@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    from app.db import database
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "ownership.db")
    ownership.initialise_quick_ownership_schema()


def _dependencies(monkeypatch, status="RUNNING", bridge=None):
    session_id = str(uuid.uuid4())
    monkeypatch.setattr(
        ownership, "get_quick_session",
        lambda requested: {"id": requested, "status": status, "execution_mode": "BROKER_EXECUTION"},
    )
    monkeypatch.setattr(
        ownership, "get_profile_broker",
        lambda requested: {
            "broker": "HEADWAY", "account_id": "6475712", "server_name": "Headway-Demo"
        },
    )
    snapshot = bridge or {
        "profile_id": "default", "broker": "HEADWAY", "account_id": "6475712",
        "server": "Headway-Demo", "account_trade_mode": "DEMO", "connected": True, "authenticated": True,
        "account_snapshot_usable": True, "trading_allowed": True,
        "demo_entry_armed": True, "positions": [],
    }
    monkeypatch.setattr(ownership, "get_bridge_status", lambda requested: snapshot)
    return session_id


def test_bind_persists_broker_identity_and_stable_tags(isolated_db, monkeypatch):
    session_id = _dependencies(monkeypatch)
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    first = ownership.bind_quick_session_ownership(session_id, "default", now=now)
    second = ownership.bind_quick_session_ownership(session_id, "default")
    assert first == second
    assert first["broker_account_id"] == "6475712"
    assert first["server_name"] == "Headway-Demo"
    assert 1 <= first["magic_number"] <= ownership.MAX_MT5_MAGIC
    assert first["comment_tag"].startswith("KQ")
    assert first["created_at"] == now.isoformat()


@pytest.mark.parametrize("status", ["CLOSING", "COMPLETED", "FAILED"])
def test_only_running_sessions_can_be_bound(isolated_db, monkeypatch, status):
    session_id = _dependencies(monkeypatch, status=status)
    with pytest.raises(ValueError, match="RUNNING"):
        ownership.bind_quick_session_ownership(session_id, "default")


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"connected": False}, "fresh authenticated MT5 bridge"),
        ({"authenticated": False}, "fresh authenticated MT5 bridge"),
        ({"account_id": "wrong"}, "does not match"),
        ({"server": "Other-Server"}, "server does not match"),
    ],
)
def test_binding_fails_closed_on_stale_or_mismatched_bridge(
    isolated_db, monkeypatch, overrides, message
):
    snapshot = {
        "profile_id": "default", "broker": "HEADWAY", "account_id": "6475712",
        "server": "Headway-Demo", "connected": True, "authenticated": True,
        "account_snapshot_usable": True, "trading_allowed": True,
    }
    snapshot.update(overrides)
    session_id = _dependencies(monkeypatch, bridge=snapshot)
    with pytest.raises(ValueError, match=message):
        ownership.bind_quick_session_ownership(session_id, "default")


def test_session_cannot_be_rebound_to_another_broker_account(isolated_db, monkeypatch):
    session_id = _dependencies(monkeypatch)
    ownership.bind_quick_session_ownership(session_id, "default")
    monkeypatch.setattr(
        ownership, "get_profile_broker",
        lambda requested: {
            "broker": "EXNESS", "account_id": "998877", "server_name": "Exness-Demo"
        },
    )
    monkeypatch.setattr(
        ownership, "get_bridge_status",
        lambda requested: {
            "profile_id": requested, "broker": "EXNESS", "account_id": "998877",
            "server": "Exness-Demo", "account_trade_mode": "DEMO", "connected": True, "authenticated": True,
            "account_snapshot_usable": True, "trading_allowed": True,
            "demo_entry_armed": True,
        },
    )
    with pytest.raises(ValueError, match="cannot be rebound"):
        ownership.bind_quick_session_ownership(session_id, "other")


def test_reconciliation_matches_magic_and_comment_and_ignores_manual_positions(
    isolated_db, monkeypatch
):
    session_id = _dependencies(monkeypatch)
    binding = ownership.bind_quick_session_ownership(session_id, "default")
    own = {
        "ticket": "1001", "position_id": "9001", "symbol": "XAUUSD",
        "magic": binding["magic_number"], "comment": binding["comment_tag"],
    }
    manual = {"ticket": "1002", "symbol": "EURUSD", "magic": 0, "comment": "manual"}
    result = ownership.identify_session_positions(session_id, {
        "profile_id": "default", "broker": "HEADWAY", "account_id": "6475712",
        "server": "Headway-Demo", "connected": True, "authenticated": True,
        "positions": [own, manual],
    })
    assert result["owned_positions"] == [own]
    assert result["owned_position_count"] == 1
    assert result["ownership_verified"] is True
    assert result["order_submission_enabled"] is False
    assert result["position_closure_enabled"] is False


@pytest.mark.parametrize("partial", ["magic", "comment"])
def test_reconciliation_blocks_partial_tag_matches(isolated_db, monkeypatch, partial):
    session_id = _dependencies(monkeypatch)
    binding = ownership.bind_quick_session_ownership(session_id, "default")
    position = {
        "ticket": "1001", "symbol": "XAUUSD",
        "magic": binding["magic_number"] if partial == "magic" else 0,
        "comment": "wrong" if partial == "magic" else binding["comment_tag"],
    }
    with pytest.raises(ValueError, match="ownership is ambiguous"):
        ownership.identify_session_positions(session_id, {
            "profile_id": "default", "broker": "HEADWAY", "account_id": "6475712",
            "server": "Headway-Demo", "connected": True, "authenticated": True,
            "positions": [position],
        })


def test_reconciliation_rejects_wrong_account_and_stale_bridge(isolated_db, monkeypatch):
    session_id = _dependencies(monkeypatch)
    ownership.bind_quick_session_ownership(session_id, "default")
    base = {
        "profile_id": "default", "broker": "HEADWAY", "account_id": "6475712",
        "server": "Headway-Demo", "connected": True, "authenticated": True, "positions": [],
    }
    wrong = dict(base, account_id="different")
    with pytest.raises(ValueError, match="does not match"):
        ownership.identify_session_positions(session_id, wrong)
    stale = dict(base, connected=False)
    with pytest.raises(ValueError, match="Fresh authenticated"):
        ownership.identify_session_positions(session_id, stale)


def test_reconciliation_rejects_duplicate_position_tickets(isolated_db, monkeypatch):
    session_id = _dependencies(monkeypatch)
    binding = ownership.bind_quick_session_ownership(session_id, "default")
    position = {
        "ticket": "1001", "symbol": "XAUUSD",
        "magic": binding["magic_number"], "comment": binding["comment_tag"],
    }
    with pytest.raises(ValueError, match="duplicate ticket"):
        ownership.identify_session_positions(session_id, {
            "profile_id": "default", "broker": "HEADWAY", "account_id": "6475712",
            "server": "Headway-Demo", "connected": True, "authenticated": True,
            "positions": [position, position],
        })


def test_reconciliation_rejects_duplicate_stable_position_identifiers(isolated_db, monkeypatch):
    session_id = _dependencies(monkeypatch)
    binding = ownership.bind_quick_session_ownership(session_id, "default")
    first = {
        "ticket": "1001", "position_id": "9001", "symbol": "XAUUSD",
        "magic": binding["magic_number"], "comment": binding["comment_tag"],
    }
    second = {**first, "ticket": "1002"}
    with pytest.raises(ValueError, match="duplicate stable position identifiers"):
        ownership.identify_session_positions(session_id, {
            "profile_id": "default", "broker": "HEADWAY", "account_id": "6475712",
            "server": "Headway-Demo", "connected": True, "authenticated": True,
            "positions": [first, second],
        })


def test_reconciliation_requires_existing_session_ownership(isolated_db):
    with pytest.raises(ValueError, match="no persisted broker ownership"):
        ownership.identify_session_positions(str(uuid.uuid4()), {})
from datetime import datetime, timezone

import pytest

from app.services import quick_session_ownership as ownership


def _pnl_dependencies(monkeypatch, *, status="RUNNING", bridge=None, history=None, positions=None):
    session = {
        "id": "session-1",
        "status": status,
        "execution_mode": "BROKER_EXECUTION",
        "started_at": "2026-12-11T10:00:00+00:00",
    }
    binding = {
        "session_id": "session-1",
        "profile_id": "default",
        "broker": "HEADWAY",
        "broker_account_id": "6475712",
        "server_name": "Headway-Demo",
        "magic_number": 12345,
        "comment_tag": "KQSESSION123",
    }
    snapshot = {
        "profile_id": "default",
        "broker": "HEADWAY",
        "account_id": "6475712",
        "server": "Headway-Demo",
        "connected": True,
        "authenticated": True,
        "account_snapshot_usable": True,
        "positions_snapshot_present": True,
        "positions_truncated": False,
        "account_currency": "USD",
    }
    snapshot.update(bridge or {})
    deal_history = {
        "connected": True,
        "deal_history_truncated": False,
        "deal_count": len(history or []),
        "deals": history or [],
    }
    captured = {}
    monkeypatch.setattr(ownership, "get_quick_session", lambda session_id: session)
    monkeypatch.setattr(ownership, "get_quick_session_ownership", lambda session_id: binding)
    monkeypatch.setattr(ownership, "get_bridge_status", lambda profile_id: snapshot)
    monkeypatch.setattr(
        ownership, "identify_session_positions",
        lambda session_id, bridge_snapshot: {
            "owned_positions": positions or [],
            "owned_position_count": len(positions or []),
        },
    )
    monkeypatch.setattr(
        ownership, "get_bridge_deal_history",
        lambda profile_id, limit, since_time_msc=None: deal_history,
    )

    def evaluate(session_id, **values):
        captured.update(values)
        return {"id": session_id, "status": status, **values}

    monkeypatch.setattr(ownership, "evaluate_quick_session", evaluate)
    monkeypatch.setattr(ownership, "refresh_closing_quick_session_pnl", evaluate)
    return captured, binding, deal_history


def test_reconcile_quick_session_pnl_uses_only_exact_session_deals_and_positions(monkeypatch):
    captured, binding, _ = _pnl_dependencies(
        monkeypatch,
        history=[
            {
                "ticket": "deal-1", "magic": 12345, "comment": "KQSESSION123",
                "time_msc": 1796983201000, "profit": 12.0, "commission": -0.5,
                "swap": -1.0, "fee": -0.1,
            },
            {
                "ticket": "manual-deal", "magic": 0, "comment": "manual",
                "time_msc": 1796983202000, "profit": 500.0, "commission": 0.0,
                "swap": 0.0, "fee": 0.0,
            },
        ],
        positions=[
            {
                "ticket": "position-1", "magic": 12345, "comment": "KQSESSION123",
                "profit": 3.0, "swap": -0.2,
            }
        ],
    )
    result = ownership.reconcile_quick_session_pnl("session-1")
    assert captured == {"realised_pnl": 11.0, "floating_pnl": 2.8, "costs": 0.6}
    assert result["net_session_pnl"] == pytest.approx(13.2)
    assert result["reconciled_deal_count"] == 1
    assert result["owned_position_count"] == 1
    assert result["order_submission_enabled"] is False
    assert result["position_closure_enabled"] is False


def test_reconcile_quick_session_pnl_folds_positive_rebates_into_realised(monkeypatch):
    captured, _, _ = _pnl_dependencies(
        monkeypatch,
        history=[
            {
                "ticket": "deal-1", "magic": 12345, "comment": "KQSESSION123",
                "time_msc": 1796983201000, "profit": 5.0, "commission": 0.2,
                "swap": 0.0, "fee": 0.1,
            }
        ],
    )
    result = ownership.reconcile_quick_session_pnl("session-1")
    assert captured == {"realised_pnl": 5.3, "floating_pnl": 0.0, "costs": 0.0}
    assert result["net_session_pnl"] == pytest.approx(5.3)


@pytest.mark.parametrize(
    ("status", "bridge", "history", "message"),
    [
        ("COMPLETED", {}, None, "Only an active"),
        ("FAILED", {}, None, "Only an active"),
        ("RUNNING", {"account_currency": "NGN"}, None, "USD broker account"),
        ("RUNNING", {}, {"deal_history_truncated": True}, "truncated"),
        ("RUNNING", {}, {"connected": False}, "unavailable"),
        ("RUNNING", {}, {"deal_count": 2}, "incomplete"),
    ],
)
def test_reconcile_quick_session_pnl_fails_closed(monkeypatch, status, bridge, history, message):
    _, _, history_snapshot = _pnl_dependencies(
        monkeypatch, status=status, bridge=bridge, history=[]
    )
    if history is not None:
        history_snapshot.update(history)
    with pytest.raises(ValueError, match=message):
        ownership.reconcile_quick_session_pnl("session-1")


def test_reconcile_quick_session_pnl_rejects_partial_deal_tag(monkeypatch):
    _, _, history = _pnl_dependencies(
        monkeypatch,
        history=[
            {
                "ticket": "deal-1", "magic": 12345, "comment": "wrong-tag",
                "time_msc": 1796983201000, "profit": 1.0, "commission": 0.0,
                "swap": 0.0, "fee": 0.0,
            }
        ],
    )
    with pytest.raises(ValueError, match="partially matches"):
        ownership.reconcile_quick_session_pnl("session-1")


def test_reconcile_quick_session_pnl_rejects_non_finite_deal_values(monkeypatch):
    _pnl_dependencies(
        monkeypatch,
        history=[
            {
                "ticket": "deal-1", "magic": 12345, "comment": "KQSESSION123",
                "time_msc": 1796983201000, "profit": float("nan"), "commission": 0.0,
                "swap": 0.0, "fee": 0.0,
            }
        ],
    )
    with pytest.raises(ValueError, match="non-finite"):
        ownership.reconcile_quick_session_pnl("session-1")



def test_reconcile_quick_session_pnl_refreshes_closing_session_without_reopening(monkeypatch):
    captured, _, _ = _pnl_dependencies(monkeypatch, status="CLOSING")
    result = ownership.reconcile_quick_session_pnl("session-1")
    assert captured == {"realised_pnl": 0.0, "floating_pnl": 0.0, "costs": 0.0}
    assert result["session"]["status"] == "CLOSING"
    assert result["order_submission_enabled"] is False
    assert result["position_closure_enabled"] is False



def test_confirm_closure_requires_fresh_reconciliation_and_flat_owned_positions(monkeypatch):
    session = {"id": "session-1", "status": "CLOSING"}
    reconciliation = {
        "ownership_verified": True, "owned_position_count": 0,
        "net_session_pnl": 12.0, "order_submission_enabled": False,
    }
    completed = {"id": "session-1", "status": "COMPLETED"}
    calls = {}
    monkeypatch.setattr(ownership, "get_quick_session", lambda session_id: session)
    monkeypatch.setattr(ownership, "reconcile_quick_session_pnl", lambda session_id: reconciliation)

    def complete(session_id, *, all_session_positions_closed):
        calls["confirmed_flat"] = all_session_positions_closed
        return completed

    monkeypatch.setattr(ownership, "complete_quick_session", complete)
    result = ownership.confirm_quick_session_closure("session-1")
    assert calls["confirmed_flat"] is True
    assert result["session"] == completed
    assert result["all_session_positions_closed"] is True
    assert result["order_submission_enabled"] is False
    assert result["position_closure_enabled"] is False


def test_confirm_closure_refuses_when_session_positions_remain(monkeypatch):
    monkeypatch.setattr(
        ownership, "get_quick_session",
        lambda session_id: {"id": session_id, "status": "CLOSING", "execution_mode": "BROKER_EXECUTION"},
    )
    monkeypatch.setattr(
        ownership, "reconcile_quick_session_pnl",
        lambda session_id: {"ownership_verified": True, "owned_position_count": 1},
    )
    monkeypatch.setattr(
        ownership, "complete_quick_session",
        lambda *args, **kwargs: pytest.fail("Completion must not run while positions remain."),
    )
    with pytest.raises(ValueError, match="still owns open broker positions"):
        ownership.confirm_quick_session_closure("session-1")


@pytest.mark.parametrize("status", ["RUNNING", "COMPLETED", "FAILED"])
def test_confirm_closure_requires_closing_session(monkeypatch, status):
    monkeypatch.setattr(
        ownership, "get_quick_session",
        lambda session_id: {"id": session_id, "status": status, "execution_mode": "BROKER_EXECUTION"},
    )
    monkeypatch.setattr(
        ownership, "reconcile_quick_session_pnl",
        lambda session_id: pytest.fail("Reconciliation must not run for a non-closing session."),
    )
    with pytest.raises(ValueError, match="Only a CLOSING"):
        ownership.confirm_quick_session_closure("session-1")



def _sizing_bridge(positions=None):
    return {
        "profile_id": "default",
        "broker": "HEADWAY",
        "account_id": "6475712",
        "server": "Headway-Demo",
        "connected": True,
        "authenticated": True,
        "account_snapshot_usable": True,
        "positions_snapshot_present": True,
        "positions_truncated": False,
        "heartbeat_age_seconds": 1.0,
        "account_trade_mode": "DEMO",
        "trading_allowed": True,
        "account_currency": "USD",
        "equity": 10000.0,
        "free_margin": 9000.0,
        "leverage": 100,
        "positions": positions or [],
        "instruments": [{
            "symbol": "EURUSD",
            "broker_symbol": "EURUSD",
            "bid": 1.10000,
            "ask": 1.10010,
            "tick_time_msc": 1765380000000,
            "trade_tick_size": 0.00001,
            "trade_tick_value_loss": 1.0,
            "contract_size": 100000.0,
            "margin_per_lot_buy": 1100.0,
            "margin_per_lot_sell": 1100.0,
            "currency_profit": "USD",
            "currency_margin": "USD",
            "volume_min": 0.01,
            "volume_max": 100.0,
            "volume_step": 0.01,
            "trade_mode": 4,
            "quote_usable": True,
        }],
    }


def _sizing_dependencies(monkeypatch, bridge):
    monkeypatch.setattr(
        ownership, "get_quick_session",
        lambda session_id: {"id": session_id, "status": "RUNNING", "execution_mode": "BROKER_EXECUTION"},
    )
    monkeypatch.setattr(
        ownership, "get_quick_session_ownership",
        lambda session_id: {
            "profile_id": "default", "broker": "HEADWAY",
            "broker_account_id": "6475712", "server_name": "Headway-Demo",
        },
    )
    monkeypatch.setattr(ownership, "get_bridge_status", lambda profile_id: bridge)
    monkeypatch.setattr(ownership, "get_profile_broker", lambda profile_id: {
        "broker": "HEADWAY", "account_id": "6475712", "server_name": "Headway-Demo",
    })
    monkeypatch.setattr(
        ownership, "identify_session_positions",
        lambda session_id, snapshot: {
            "broker": "HEADWAY", "account_id": "6475712",
            "owned_position_count": sum(
                1 for item in snapshot["positions"]
                if item.get("magic") == 12345 and item.get("comment") == "KQSESSION01"
            ),
        },
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"positions_snapshot_present": False},
        {"positions_snapshot_present": None},
        {"positions_truncated": True},
        {"heartbeat_age_seconds": 21.0},
        {"account_trade_mode": "UNKNOWN"},
        {"trading_allowed": False},
    ],
)
def test_quick_session_sizing_preflight_requires_fresh_complete_authorized_snapshot(
    monkeypatch, overrides,
):
    bridge = {**_sizing_bridge(), **overrides}
    _sizing_dependencies(monkeypatch, bridge)
    with pytest.raises(ValueError):
        ownership.calculate_quick_session_sizing_preflight(
            "session-1", symbol="EURUSD", direction="BUY",
            stop_loss=1.09910, risk_budget_percent=1.0,
        )


def test_quick_session_sizing_preflight_uses_broker_metadata_and_no_execution(monkeypatch):
    bridge = _sizing_bridge()
    _sizing_dependencies(monkeypatch, bridge)
    result = ownership.calculate_quick_session_sizing_preflight(
        "session-1", symbol="EURUSD", direction="BUY",
        stop_loss=1.09910, risk_budget_percent=1.0,
    )
    sizing = result["sizing"]["sizing"]
    assert sizing["approved"] is True
    assert sizing["volume"] > 0
    assert sizing["estimated_risk"] <= sizing["risk_cap"]
    assert result["existing_supported_symbol_risk"] == 0
    assert result["supported_symbol_position_count"] == 0
    assert result["order_submission_enabled"] is False
    assert result["position_closure_enabled"] is False


def test_quick_session_sizing_preflight_accounts_for_manual_position_risk(monkeypatch):
    bridge = _sizing_bridge(positions=[{
        "ticket": "1001", "position_id": "9001", "symbol": "EURUSD",
        "direction": "BUY", "volume": 0.10, "price_open": 1.10000,
        "price_current": 1.10010, "profit": 1.0, "swap": 0.0,
        "stop_loss": 1.09900, "take_profit": None,
        "magic": 0, "comment": "manual",
    }])
    _sizing_dependencies(monkeypatch, bridge)
    result = ownership.calculate_quick_session_sizing_preflight(
        "session-1", symbol="EURUSD", direction="BUY",
        stop_loss=1.09910, risk_budget_percent=1.0,
    )
    assert result["existing_supported_symbol_risk"] == pytest.approx(10.0)
    assert result["supported_symbol_position_count"] == 1
    assert result["session_owned_position_count"] == 0
    assert result["sizing"]["sizing"]["remaining_risk"] == pytest.approx(90.0)


def test_quick_session_sizing_preflight_blocks_open_positions_without_stop_loss(monkeypatch):
    bridge = _sizing_bridge(positions=[{
        "ticket": "1001", "position_id": "9001", "symbol": "EURUSD",
        "direction": "BUY", "volume": 0.10, "price_open": 1.10000,
        "price_current": 1.10010, "profit": 1.0, "swap": 0.0,
        "stop_loss": None, "take_profit": None,
        "magic": 0, "comment": "manual",
    }])
    _sizing_dependencies(monkeypatch, bridge)
    with pytest.raises(ValueError, match="must have a valid broker-side stop loss"):
        ownership.calculate_quick_session_sizing_preflight(
            "session-1", symbol="EURUSD", direction="BUY",
            stop_loss=1.09910, risk_budget_percent=1.0,
        )


def test_quick_session_sizing_preflight_requires_running_session(monkeypatch):
    monkeypatch.setattr(
        ownership, "get_quick_session",
        lambda session_id: {"id": session_id, "status": "CLOSING"},
    )
    monkeypatch.setattr(
        ownership, "get_quick_session_ownership",
        lambda session_id: pytest.fail("Ownership must not be read for a closing session."),
    )
    with pytest.raises(ValueError, match="RUNNING"):
        ownership.calculate_quick_session_sizing_preflight(
            "session-1", symbol="EURUSD", direction="BUY",
            stop_loss=1.09910, risk_budget_percent=1.0,
        )



def test_virtual_demo_session_cannot_be_bound_to_broker(isolated_db, monkeypatch):
    session_id = _dependencies(monkeypatch)
    monkeypatch.setattr(
        ownership, "get_quick_session",
        lambda requested: {
            "id": requested, "status": "RUNNING", "execution_mode": "VIRTUAL_DEMO",
        },
    )
    with pytest.raises(ValueError, match="BROKER_EXECUTION"):
        ownership.bind_quick_session_ownership(session_id, "default")


def test_virtual_demo_session_cannot_reconcile_broker_pnl(monkeypatch):
    _pnl_dependencies(monkeypatch)
    monkeypatch.setattr(
        ownership, "get_quick_session",
        lambda session_id: {
            "id": session_id, "status": "RUNNING", "execution_mode": "VIRTUAL_DEMO",
            "started_at": "2026-12-11T10:00:00+00:00",
        },
    )
    with pytest.raises(ValueError, match="BROKER_EXECUTION"):
        ownership.reconcile_quick_session_pnl("session-1")


def test_process_quick_broker_session_queues_closure_only_for_owned_demo_positions(monkeypatch):
    session = {"id":"session-1","status":"CLOSING","execution_mode":"BROKER_EXECUTION"}
    ownership_record = {
        "profile_id":"default","magic_number":12345,"comment_tag":"KQSESSION01",
    }
    owned = [{
        "ticket":"1001","volume":0.10,"symbol":"EURUSD",
        "magic":12345,"comment":"KQSESSION01",
    }]
    monkeypatch.setattr(ownership,"get_quick_session",lambda session_id:session)
    monkeypatch.setattr(ownership,"reconcile_quick_session_pnl",lambda session_id:{
        "session":session,"owned_position_count":1,"net_session_pnl":15.0,
    })
    monkeypatch.setattr(ownership,"get_quick_session_ownership",lambda session_id:ownership_record)
    monkeypatch.setattr(ownership,"get_bridge_status",lambda profile_id:{"connected":True,"authenticated":True,"account_snapshot_usable":True,"positions":owned,"positions_snapshot_present":True,"positions_truncated":False})
    monkeypatch.setattr(ownership,"identify_session_positions",lambda session_id,bridge:{
        "owned_positions":owned,"owned_position_count":1,
    })
    calls=[]
    monkeypatch.setattr(
        ownership,"queue_demo_position_management",
        lambda *args,**kwargs: (calls.append((args,kwargs)) or {"command_id":"close-1","state":"QUEUED"}),
    )
    result=ownership.process_quick_broker_session("session-1")
    assert result["status"]=="closing_commands_queued"
    assert result["session"] is session
    assert result["owned_positions_remaining"]==1
    assert calls[0][1]["action"]=="CLOSE"
    assert calls[0][1]["position_ticket"]=="1001"
    assert calls[0][1]["close_volume"]==pytest.approx(0.10)
    assert calls[0][1]["owner_magic"]==12345
    assert calls[0][1]["owner_comment"]=="KQSESSION01"
    assert result["order_submission_enabled"] is False


def test_closing_quick_session_still_queues_owned_closes_when_deal_history_is_incomplete(monkeypatch):
    session = {"id": "session-1", "status": "CLOSING", "execution_mode": "BROKER_EXECUTION"}
    ownership_record = {
        "profile_id": "default", "magic_number": 12345, "comment_tag": "KQSESSION01",
    }
    owned = [{
        "ticket": "1001", "volume": 0.10, "symbol": "XAUUSD",
        "magic": 12345, "comment": "KQSESSION01",
    }]
    monkeypatch.setattr(ownership, "get_quick_session", lambda session_id: session)
    monkeypatch.setattr(
        ownership, "reconcile_quick_session_pnl",
        lambda session_id: (_ for _ in ()).throw(ValueError("Broker deal history is truncated.")),
    )
    monkeypatch.setattr(ownership, "get_quick_session_ownership", lambda session_id: ownership_record)
    monkeypatch.setattr(ownership, "get_bridge_status", lambda profile_id: {"connected":True,"authenticated":True,"account_snapshot_usable":True,"positions": owned,"positions_snapshot_present":True,"positions_truncated":False})
    monkeypatch.setattr(ownership, "identify_session_positions", lambda session_id, bridge: {
        "owned_positions": owned, "owned_position_count": 1,
    })
    monkeypatch.setattr(ownership, "BROKER_COMMANDS_ENABLED", True)
    queued = []
    monkeypatch.setattr(
        ownership, "queue_demo_position_management",
        lambda *args, **kwargs: queued.append(kwargs) or {"command_id": "close-1", "state": "QUEUED"},
    )

    result = ownership.process_quick_broker_session("session-1")

    assert result["status"] == "closing_commands_queued"
    assert result["reconciliation"]["status"] == "blocked"
    assert "truncated" in result["reconciliation_error"]
    assert len(queued) == 1
    assert queued[0]["action"] == "CLOSE"
    assert queued[0]["position_ticket"] == "1001"
    assert result["order_submission_enabled"] is False


def test_expired_quick_session_deadline_closes_even_when_pnl_reconciliation_fails(monkeypatch):
    session = {"id": "session-1", "status": "RUNNING", "execution_mode": "BROKER_EXECUTION"}
    closing = {**session, "status": "CLOSING", "close_reason": "MAXIMUM_DURATION_REACHED"}
    ownership_record = {
        "profile_id": "default", "magic_number": 12345, "comment_tag": "KQSESSION01",
    }
    monkeypatch.setattr(ownership, "get_quick_session", lambda session_id: session)
    monkeypatch.setattr(
        ownership, "reconcile_quick_session_pnl",
        lambda session_id: (_ for _ in ()).throw(ValueError("Broker deal history is truncated.")),
    )
    deadline_calls = []
    monkeypatch.setattr(
        ownership, "request_quick_session_close_if_deadline",
        lambda session_id: deadline_calls.append(session_id) or closing,
    )
    monkeypatch.setattr(ownership, "get_quick_session_ownership", lambda session_id: ownership_record)
    monkeypatch.setattr(ownership, "get_bridge_status", lambda profile_id: {"connected":True,"authenticated":True,"account_snapshot_usable":True,"positions": [],"positions_snapshot_present":True,"positions_truncated":False})
    monkeypatch.setattr(ownership, "identify_session_positions", lambda session_id, bridge: {
        "owned_positions": [], "owned_position_count": 0,
    })
    monkeypatch.setattr(
        ownership, "confirm_quick_session_closure",
        lambda session_id: (_ for _ in ()).throw(AssertionError("Must not complete with unverified final P/L.")),
    )

    result = ownership.process_quick_broker_session("session-1")

    assert deadline_calls == ["session-1"]
    assert result["status"] == "closing_reconciliation_pending"
    assert result["session"]["status"] == "CLOSING"
    assert result["owned_positions_remaining"] == 0
    assert result["all_session_positions_closed"] is True
    assert result["order_submission_enabled"] is False


def test_closing_quick_session_cannot_claim_flat_from_missing_position_snapshot(monkeypatch):
    session = {"id": "session-1", "status": "CLOSING", "execution_mode": "BROKER_EXECUTION"}
    monkeypatch.setattr(ownership, "get_quick_session", lambda session_id: session)
    monkeypatch.setattr(
        ownership, "reconcile_quick_session_pnl",
        lambda session_id: (_ for _ in ()).throw(ValueError("Broker deal history is truncated.")),
    )
    monkeypatch.setattr(ownership, "get_quick_session_ownership", lambda session_id: {
        "profile_id": "default", "magic_number": 12345, "comment_tag": "KQSESSION01",
    })
    monkeypatch.setattr(ownership, "get_bridge_status", lambda profile_id: {
        "connected": True, "authenticated": True, "account_snapshot_usable": True,
        "positions": [], "positions_snapshot_present": False, "positions_truncated": False,
    })
    monkeypatch.setattr(ownership, "identify_session_positions", lambda session_id, bridge: {
        "owned_positions": [], "owned_position_count": 0,
    })

    with pytest.raises(ValueError, match="complete authenticated MT5 position snapshot"):
        ownership.process_quick_broker_session("session-1")


def test_process_quick_broker_session_completes_only_after_broker_reports_flat(monkeypatch):
    session = {"id":"session-1","status":"CLOSING","execution_mode":"BROKER_EXECUTION"}
    completed={"id":"session-1","status":"COMPLETED"}
    monkeypatch.setattr(ownership,"get_quick_session",lambda session_id:session)
    monkeypatch.setattr(ownership,"reconcile_quick_session_pnl",lambda session_id:{
        "session":session,"owned_position_count":0,"net_session_pnl":12.0,
    })
    monkeypatch.setattr(ownership,"get_quick_session_ownership",lambda session_id:{
        "profile_id":"default","magic_number":12345,"comment_tag":"KQSESSION01",
    })
    monkeypatch.setattr(ownership,"get_bridge_status",lambda profile_id:{"connected":True,"authenticated":True,"account_snapshot_usable":True,"positions":[],"positions_snapshot_present":True,"positions_truncated":False})
    monkeypatch.setattr(ownership,"identify_session_positions",lambda session_id,bridge:{
        "owned_positions":[],"owned_position_count":0,
    })
    monkeypatch.setattr(ownership,"confirm_quick_session_closure",lambda session_id:{
        "session":completed,"final_reconciliation":{"owned_position_count":0},
    })
    result=ownership.process_quick_broker_session("session-1")
    assert result["status"]=="completed"
    assert result["session"] is completed
    assert result["all_session_positions_closed"] is True
    assert result["order_submission_enabled"] is False




def test_quick_pnl_reconciliation_requires_explicit_position_snapshot(monkeypatch):
    _pnl_dependencies(monkeypatch, bridge={"positions_snapshot_present": False})
    with pytest.raises(ValueError, match="complete authenticated broker position snapshot"):
        ownership.reconcile_quick_session_pnl("session-1")


def test_quick_pnl_reconciliation_refuses_incomplete_position_snapshot(monkeypatch):
    _pnl_dependencies(monkeypatch)
    monkeypatch.setattr(ownership, "get_bridge_status", lambda profile_id: {
        "profile_id": "default", "broker": "HEADWAY", "account_id": "6475712",
        "server": "Headway-Demo", "connected": True, "authenticated": True,
        "account_snapshot_usable": False, "positions_truncated": True,
        "account_currency": "USD", "positions": [],
    })
    with pytest.raises(ValueError, match="complete authenticated broker position snapshot"):
        ownership.reconcile_quick_session_pnl("session-1")

def test_session_pnl_includes_close_deals_with_management_suffix(monkeypatch):
    _pnl_dependencies(monkeypatch)
    session={"id":"session-1","status":"CLOSING","execution_mode":"BROKER_EXECUTION",
             "started_at":"2026-12-11T10:00:00+00:00"}
    ownership_record={"profile_id":"default","broker":"HEADWAY","broker_account_id":"6475712",
                      "server_name":"Headway-Demo","magic_number":12345,"comment_tag":"KQSESSION01"}
    bridge={
        "profile_id":"default","broker":"HEADWAY","account_id":"6475712","server":"Headway-Demo",
        "connected":True,"authenticated":True,"account_snapshot_usable":True,
        "positions_snapshot_present":True,"positions_truncated":False,
        "account_currency":"USD","positions":[],
    }
    deal={
        "ticket":"deal-1","position_id":"9001","magic":12345,
        "comment":"KQSESSION01:abcdef012345","time_msc":int(datetime(2026,12,11,10,1,tzinfo=timezone.utc).timestamp()*1000),
        "profit":12.0,"commission":-0.5,"swap":0.0,"fee":0.0,
    }
    monkeypatch.setattr(ownership,"get_quick_session",lambda session_id:session)
    monkeypatch.setattr(ownership,"get_quick_session_ownership",lambda session_id:ownership_record)
    monkeypatch.setattr(ownership,"get_bridge_status",lambda profile_id:bridge)
    monkeypatch.setattr(ownership,"identify_session_positions",lambda session_id,snapshot:{
        "owned_positions":[],"owned_position_count":0,
    })
    monkeypatch.setattr(ownership,"get_bridge_deal_history",lambda *args,**kwargs:{
        "connected":True,"deal_history_truncated":False,"deals":[deal],"deal_count":1,
    })
    persisted={}
    def refresh(session_id,**kwargs):
        persisted.update(kwargs)
        return {**session,**kwargs,"status":"CLOSING"}
    monkeypatch.setattr(ownership,"refresh_closing_quick_session_pnl",refresh)
    result=ownership.reconcile_quick_session_pnl("session-1")
    assert result["realised_pnl"]==pytest.approx(12.0)
    assert result["costs"]==pytest.approx(0.5)
    assert result["net_session_pnl"]==pytest.approx(11.5)




def test_active_quick_reconciliation_updates_only_matching_profile_without_orders(monkeypatch):
    sessions = [
        {"id": "quick-a", "account_id": "broker:default:6475712", "status": "RUNNING", "execution_mode": "BROKER_EXECUTION"},
        {"id": "quick-b", "account_id": "broker:other:998877", "status": "CLOSING", "execution_mode": "BROKER_EXECUTION"},
    ]
    owners = {
        "quick-a": {"profile_id": "default"},
        "quick-b": {"profile_id": "other"},
    }
    reconciled = []
    monkeypatch.setattr(
        "app.services.quick_trading.list_active_quick_sessions",
        lambda mode: sessions,
    )
    monkeypatch.setattr(
        ownership, "get_quick_session_ownership",
        lambda session_id: owners[session_id],
    )
    monkeypatch.setattr(
        ownership, "reconcile_quick_session_pnl",
        lambda session_id: (
            reconciled.append(session_id)
            or {"ownership_verified": True, "owned_position_count": 2,
                "reconciled_deal_count": 4, "net_session_pnl": 12.5}
        ),
    )

    result = ownership.reconcile_active_quick_broker_sessions("default")
    assert result["status"] == "complete"
    assert result["sessions_considered"] == 1
    assert result["sessions_reconciled"] == 1
    assert reconciled == ["quick-a"]
    assert result["order_submission_enabled"] is False
    assert result["position_management_enabled"] is False




def test_closing_quick_session_with_positions_blocks_recovery(monkeypatch):
    monkeypatch.setattr(
        "app.services.quick_trading.list_active_quick_sessions",
        lambda mode: [{
            "id": "quick-closing", "account_id": "broker:default:6475712",
            "status": "CLOSING", "execution_mode": "BROKER_EXECUTION",
        }],
    )
    monkeypatch.setattr(
        ownership, "get_quick_session_ownership",
        lambda session_id: {"profile_id": "default"},
    )
    monkeypatch.setattr(
        ownership, "reconcile_quick_session_pnl",
        lambda session_id: {
            "ownership_verified": True, "owned_position_count": 1,
            "session": {"status": "CLOSING"}, "net_session_pnl": 10.0,
        },
    )
    result = ownership.reconcile_active_quick_broker_sessions("default")
    assert result["status"] == "blocked"
    assert result["blocked_sessions"][0]["reason"] == "QUICK_SESSION_CLOSING_POSITIONS_REMAIN"
    assert result["order_submission_enabled"] is False


def test_flat_closing_quick_session_is_confirmed_without_order_submission(monkeypatch):
    monkeypatch.setattr(
        "app.services.quick_trading.list_active_quick_sessions",
        lambda mode: [{
            "id": "quick-flat", "account_id": "broker:default:6475712",
            "status": "CLOSING", "execution_mode": "BROKER_EXECUTION",
        }],
    )
    monkeypatch.setattr(
        ownership, "get_quick_session_ownership",
        lambda session_id: {"profile_id": "default"},
    )
    monkeypatch.setattr(
        ownership, "reconcile_quick_session_pnl",
        lambda session_id: {
            "ownership_verified": True, "owned_position_count": 0,
            "session": {"status": "CLOSING"}, "net_session_pnl": 10.0,
        },
    )
    confirmed = []
    monkeypatch.setattr(
        ownership, "confirm_quick_session_closure",
        lambda session_id: (
            confirmed.append(session_id)
            or {"all_session_positions_closed": True}
        ),
    )
    result = ownership.reconcile_active_quick_broker_sessions("default")
    assert result["status"] == "complete"
    assert result["sessions_reconciled"] == 1
    assert confirmed == ["quick-flat"]
    assert result["order_submission_enabled"] is False

def test_active_quick_reconciliation_fails_closed_for_missing_ownership(monkeypatch):
    monkeypatch.setattr(
        "app.services.quick_trading.list_active_quick_sessions",
        lambda mode: [{"id": "quick-unbound", "account_id": "broker:default:6475712", "status": "RUNNING"}],
    )
    monkeypatch.setattr(ownership, "get_quick_session_ownership", lambda session_id: None)
    result = ownership.reconcile_active_quick_broker_sessions("default")
    assert result["status"] == "blocked"
    assert result["blocked_sessions"][0]["reason"] == "ACTIVE_QUICK_SESSION_OWNERSHIP_MISSING"
    assert result["order_submission_enabled"] is False


def test_live_quick_session_binding_requires_identity_but_not_execution_permission(isolated_db, monkeypatch):
    snapshot={
        "profile_id":"default","broker":"HEADWAY","account_id":"6475712",
        "server":"Headway-Live","account_trade_mode":"REAL",
        "connected":True,"authenticated":True,
        "account_snapshot_usable":True,"trading_allowed":True,
    }
    session_id=_dependencies(monkeypatch,bridge=snapshot)
    monkeypatch.setattr(ownership,"get_profile_broker",lambda profile_id:{
        "broker":"HEADWAY","account_id":"6475712","server_name":"Headway-Live",
    })
    bound=ownership.bind_quick_session_ownership(session_id,"default")
    assert bound["server_name"]=="Headway-Live"
    assert bound["broker_account_id"]=="6475712"


def test_session_position_identity_accepts_origin_command_suffix(isolated_db, monkeypatch):
    session_id=_dependencies(monkeypatch)
    binding=ownership.bind_quick_session_ownership(session_id,"default")
    result=ownership.identify_session_positions(session_id,{
        "profile_id":"default","broker":"HEADWAY","account_id":"6475712",
        "server":"Headway-Demo","account_trade_mode":"DEMO","connected":True,"authenticated":True,
        "positions":[{
            "ticket":"1001","position_id":"9001","magic":binding["magic_number"],
            "comment":binding["comment_tag"]+":abcdef0123456789",
        }],
    })
    assert result["owned_position_count"]==1
    assert result["ownership_verified"] is True

def test_quick_session_schema_migrates_legacy_broker_sessions_without_losing_rows(
    isolated_db,
):
    from app.db.database import get_connection
    from app.services import quick_trading

    with get_connection() as db:
        db.execute("""
            CREATE TABLE quick_trading_sessions (
                id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL,
                execution_mode TEXT NOT NULL DEFAULT 'VIRTUAL_DEMO'
                    CHECK(execution_mode IN ('VIRTUAL_DEMO', 'BROKER_MONITOR_ONLY')),
                profit_target REAL NOT NULL,
                started_at TEXT NOT NULL,
                deadline_at TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN
                    ('RUNNING', 'CLOSING', 'COMPLETED', 'FAILED')),
                realised_pnl REAL NOT NULL DEFAULT 0,
                floating_pnl REAL NOT NULL DEFAULT 0,
                costs REAL NOT NULL DEFAULT 0,
                net_session_pnl REAL NOT NULL DEFAULT 0,
                close_reason TEXT,
                close_requested_at TEXT,
                completed_at TEXT,
                failure_reason TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        db.execute("""
            INSERT INTO quick_trading_sessions (
                id, account_id, execution_mode, profit_target, started_at,
                deadline_at, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            "legacy-broker-session", "broker:default:6475712",
            "BROKER_MONITOR_ONLY", 250.0,
            "2026-12-24T10:00:00+00:00", "2026-12-24T10:30:00+00:00",
            "RUNNING", "2026-12-24T10:00:00+00:00", "2026-12-24T10:00:00+00:00",
        ))

    quick_trading.initialise_quick_session_schema()

    with get_connection() as db:
        row = db.execute(
            "SELECT * FROM quick_trading_sessions WHERE id=?",
            ("legacy-broker-session",),
        ).fetchone()
        schema = db.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='quick_trading_sessions'"
        ).fetchone()["sql"]
        assert row["execution_mode"] == "BROKER_EXECUTION"
        assert row["account_id"] == "broker:default:6475712"
        assert "BROKER_EXECUTION" in schema
        assert "BROKER_MONITOR_ONLY" not in schema




def test_process_quick_broker_session_selects_only_quick_owned_candidates(isolated_db, monkeypatch):
    from datetime import timedelta

    session_id = _dependencies(monkeypatch)
    session = {
        "id": session_id, "status": "RUNNING",
        "execution_mode": "BROKER_EXECUTION",
    }
    ownership_record = {
        "profile_id": "default", "broker": "HEADWAY",
        "broker_account_id": "6475712", "server_name": "Headway-Demo",
    }
    monkeypatch.setattr(ownership, "get_quick_session", lambda requested: session)
    monkeypatch.setattr(
        ownership, "reconcile_quick_session_pnl",
        lambda requested: {"session": session, "net_session_pnl": 0.0},
    )
    monkeypatch.setattr(
        ownership, "get_quick_session_ownership",
        lambda requested: ownership_record,
    )
    monkeypatch.setattr(ownership, "_execution_terminal", lambda *args: True)
    monkeypatch.setattr(ownership, "BROKER_ORDER_SUBMISSION_ENABLED", True)
    monkeypatch.setattr(ownership, "QUICK_ENTRY_SUBMISSION_ENABLED", True)

    now = datetime.now(timezone.utc)
    expires = (now + timedelta(minutes=2)).isoformat()
    with ownership.get_connection() as db:
        db.execute("""
            CREATE TABLE live_bridge_signals (
                signal_id TEXT PRIMARY KEY, profile_id TEXT, broker TEXT,
                account_id TEXT, owner_strategy TEXT, state TEXT,
                expires_at TEXT, created_at TEXT
            )
        """)
        # More than the processor's ten-row batch of Long signals must not
        # starve a valid Quick candidate from the same broker account.
        for index in range(10):
            db.execute("""
                INSERT INTO live_bridge_signals VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                f"long-{index}", "default", "HEADWAY", "6475712",
                "LONG", "ACKNOWLEDGED", expires, now.isoformat(),
            ))
        db.execute("""
            INSERT INTO live_bridge_signals VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            "quick-1", "default", "HEADWAY", "6475712",
            "QUICK", "ACKNOWLEDGED", expires, now.isoformat(),
        ))

    queued = []
    monkeypatch.setattr(
        ownership, "queue_quick_session_entry",
        lambda profile_id, requested_session, signal_id: (
            queued.append(signal_id) or {"signal_id": signal_id}
        ),
    )
    result = ownership.process_quick_broker_session(session_id)

    assert queued == ["quick-1"]
    assert [item["signal_id"] for item in result["entry_commands"]] == ["quick-1"]

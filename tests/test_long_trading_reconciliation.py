from contextlib import contextmanager
import sqlite3

import pytest

from app.services import long_trading_ownership as ownership


from app.api.live_routes import BridgeHeartbeatRequest, broker_deal_history_is_complete


@pytest.mark.parametrize(
    "payload_forward,payload_audit,history_forward,history_audit,expected",
    [
        (False, False, False, False, True),
        (False, True, False, False, False),
        (False, False, False, True, False),
        (True, False, False, False, False),
        (False, False, True, False, False),
    ],
)
def test_long_reconciliation_requires_both_complete_mt5_deal_lanes(
    payload_forward, payload_audit, history_forward, history_audit, expected
):
    payload = BridgeHeartbeatRequest(
        broker="HEADWAY", account_id="demo-200", terminal_connected=True,
        authenticated=True, deal_history_truncated=payload_forward,
        deal_history_audit_truncated=payload_audit,
        deal_history_audit_lookback_hours=2160,
    )
    history = {
        "deal_count": 1, "deals": [{"ticket": "deal-1"}],
        "deal_history_truncated": history_forward,
        "deal_history_audit_truncated": history_audit,
        "deal_history_audit_lookback_hours": 2160,
    }
    assert broker_deal_history_is_complete(payload, history) is expected


def test_long_reconciliation_rejects_missing_audit_completeness_evidence():
    payload = BridgeHeartbeatRequest(
        broker="HEADWAY", account_id="demo-200", terminal_connected=True,
        authenticated=True, deal_history_truncated=False,
        deal_history_audit_truncated=False,
        deal_history_audit_lookback_hours=2160,
    )
    # A zero-deal list without the independent audit-lane metadata is not
    # proof that the terminal completed the full broker-history scan.
    history = {"deal_count": 0, "deals": [], "deal_history_truncated": False}
    assert broker_deal_history_is_complete(payload, history) is False


def test_long_reconciliation_accepts_proven_empty_history_window():
    payload = BridgeHeartbeatRequest(
        broker="HEADWAY", account_id="demo-200", terminal_connected=True,
        authenticated=True, deal_history_truncated=False,
        deal_history_audit_truncated=False,
        deal_history_audit_lookback_hours=2160,
    )
    history = {
        "deal_count": 0, "deals": [],
        "deal_history_truncated": False,
        "deal_history_audit_truncated": False,
        "deal_history_audit_lookback_hours": 2160,
    }
    assert broker_deal_history_is_complete(payload, history) is True


def test_long_reconciliation_rejects_deal_history_count_mismatch():
    payload = BridgeHeartbeatRequest(
        broker="HEADWAY", account_id="demo-200", terminal_connected=True,
        authenticated=True, deal_history_truncated=False,
        deal_history_audit_truncated=False,
        deal_history_audit_lookback_hours=2160,
    )
    history = {
        "deal_count": 2, "deals": [{"ticket": "deal-1"}],
        "deal_history_truncated": False, "deal_history_audit_truncated": False,
        "deal_history_audit_lookback_hours": 2160,
    }
    assert broker_deal_history_is_complete(payload, history) is False



@pytest.mark.parametrize("lookback_hours", [0, 719, 2159])
def test_long_reconciliation_rejects_incomplete_audit_lookback_scope(lookback_hours):
    payload = BridgeHeartbeatRequest(
        broker="HEADWAY", account_id="demo-200", terminal_connected=True,
        authenticated=True, deal_history_truncated=False,
        deal_history_audit_truncated=False,
        deal_history_audit_lookback_hours=lookback_hours,
    )
    history = {
        "deal_count": 0, "deals": [],
        "deal_history_truncated": False,
        "deal_history_audit_truncated": False,
        "deal_history_audit_lookback_hours": lookback_hours,
    }
    assert broker_deal_history_is_complete(payload, history) is False


def test_long_reconciliation_rejects_history_scope_metadata_mismatch():
    payload = BridgeHeartbeatRequest(
        broker="HEADWAY", account_id="demo-200", terminal_connected=True,
        authenticated=True, deal_history_truncated=False,
        deal_history_audit_truncated=False,
        deal_history_audit_lookback_hours=2160,
    )
    history = {
        "deal_count": 0, "deals": [],
        "deal_history_truncated": False,
        "deal_history_audit_truncated": False,
        "deal_history_audit_lookback_hours": 720,
    }
    assert broker_deal_history_is_complete(payload, history) is False

@pytest.fixture
def ledger_env(tmp_path, monkeypatch):
    path = tmp_path / "long-ledger.db"

    @contextmanager
    def connect():
        db = sqlite3.connect(path)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    binding = {
        "broker": "HEADWAY",
        "account_id": "demo-200",
        "server_name": "Headway-Demo",
    }
    bridge = {
        "profile_id": "profile-ledger",
        "connected": True,
        "authenticated": True,
        "broker": "HEADWAY",
        "account_id": "demo-200",
        "server": "Headway-Demo",
        "account_trade_mode": "DEMO",
        "account_snapshot_usable": True,
        "trading_allowed": True,
        "positions": [],
    }
    monkeypatch.setattr(ownership, "get_connection", connect)
    monkeypatch.setattr(ownership, "get_profile_broker", lambda profile_id: binding)
    monkeypatch.setattr(ownership, "get_bridge_status", lambda profile_id: bridge)
    ownership.initialise_long_trading_schema()
    owner = ownership.bind_long_trading_account("profile-ledger")
    return owner, bridge, connect


def _insert_open_ledger(connect, owner, ticket):
    with connect() as db:
        db.execute(
            """INSERT INTO long_trading_position_ledger
            (profile_id,broker,broker_account_id,server_name,position_ticket,symbol,
             direction,volume,entry_price,status,opened_at,last_reconciled_at)
            VALUES (?,?,?,?,?,?,?,?,?,'OPEN','2026-12-12T00:00:00+00:00',
                    '2026-12-12T00:00:00+00:00')""",
            ("profile-ledger", owner["broker"], owner["broker_account_id"],
             owner["server_name"], ticket, "EURUSD", "BUY", 0.10, 1.1000),
        )


def _owned_deal(owner, ticket, entry, *, volume=0.10, profit=0.0,
                commission=0.0, swap=0.0, fee=0.0, direction=None):
    if direction is None:
        direction = "BUY" if entry == "IN" else "SELL"
    return {
        "ticket": "deal-" + ticket + "-" + entry,
        "position_id": ticket,
        "entry": entry,
        "direction": direction,
        "volume": volume,
        "profit": profit,
        "commission": commission,
        "swap": swap,
        "fee": fee,
        "magic": owner["magic_number"],
        "comment": owner["comment_tag"] + ":abcdef012345",
    }


def test_truncated_position_snapshot_never_marks_missing_long_ticket_closed(ledger_env):
    owner, bridge, connect = ledger_env
    _insert_open_ledger(connect, owner, "7001")
    result = ownership.reconcile_long_position_ledger(
        "profile-ledger", bridge,
        [_owned_deal(owner, "7001", "OUT", profit=2.0)],
        deals_complete=True, positions_complete=False,
    )
    with connect() as db:
        row = db.execute(
            "SELECT status FROM long_trading_position_ledger WHERE position_ticket='7001'"
        ).fetchone()
    assert row["status"] == "OPEN"
    assert result["positions_complete"] is False
    assert result["closure_accounting_status"] == "held_open_incomplete_position_snapshot"


def test_complete_snapshot_can_reconcile_confirmed_long_closure_with_costs(ledger_env):
    owner, bridge, connect = ledger_env
    _insert_open_ledger(connect, owner, "7002")
    deals = [
        _owned_deal(owner, "7002", "IN", commission=-0.20),
        _owned_deal(owner, "7002", "OUT", profit=3.50, commission=-0.10,
                    swap=-0.05, fee=-0.02),
    ]
    result = ownership.reconcile_long_position_ledger(
        "profile-ledger", bridge, deals, deals_complete=True, positions_complete=True,
    )
    with connect() as db:
        row = db.execute(
            """SELECT status,gross_pnl,commission,swap,fees,net_pnl
            FROM long_trading_position_ledger WHERE position_ticket='7002'"""
        ).fetchone()
    assert result["closure_accounting_status"] == "complete"
    assert row["status"] == "CLOSED"
    assert row["gross_pnl"] == pytest.approx(3.50)
    assert row["commission"] == pytest.approx(-0.30)
    assert row["swap"] == pytest.approx(-0.05)
    assert row["fees"] == pytest.approx(-0.02)
    assert row["net_pnl"] == pytest.approx(3.13)


def test_open_long_position_reconciles_partial_exit_and_floating_pnl(ledger_env):
    owner, bridge, _ = ledger_env
    position = {
        "ticket": "7003", "position_id": "7003", "symbol": "EURUSD",
        "type": "BUY", "volume": 0.06, "price_open": 1.1000,
        "profit": 1.25, "swap": -0.03, "magic": owner["magic_number"],
        "comment": owner["comment_tag"] + ":abcdef012345",
    }
    bridge = {**bridge, "positions": [position]}
    deals = [
        _owned_deal(owner, "7003", "IN", volume=0.10, commission=-0.20),
        _owned_deal(owner, "7003", "OUT", volume=0.04, profit=0.80,
                    commission=-0.08, fee=-0.01),
    ]
    result = ownership.reconcile_long_position_ledger(
        "profile-ledger", bridge, deals, deals_complete=True, positions_complete=True,
    )
    with ownership.get_connection() as db:
        row = db.execute(
            """SELECT status,volume,original_volume,gross_pnl,commission,swap,fees,net_pnl
            FROM long_trading_position_ledger WHERE position_ticket='7003'"""
        ).fetchone()
    assert result["open_position_count"] == 1
    assert row["status"] == "OPEN"
    assert row["volume"] == pytest.approx(0.06)
    assert row["original_volume"] == pytest.approx(0.10)
    assert row["gross_pnl"] == pytest.approx(2.05)
    assert row["commission"] == pytest.approx(-0.28)
    assert row["swap"] == pytest.approx(-0.03)
    assert row["fees"] == pytest.approx(-0.01)
    assert row["net_pnl"] == pytest.approx(1.73)

def test_missing_exit_deal_keeps_ledger_open_even_with_complete_position_snapshot(ledger_env):
    """A short telemetry history window must never invent a closure or final P/L."""
    owner, bridge, connect = ledger_env
    _insert_open_ledger(connect, owner, "7004")
    result = ownership.reconcile_long_position_ledger(
        "profile-ledger", bridge, [], deals_complete=True, positions_complete=True,
    )
    with connect() as db:
        row = db.execute(
            "SELECT status,net_pnl FROM long_trading_position_ledger WHERE position_ticket='7004'"
        ).fetchone()
    assert row["status"] == "OPEN"
    assert row["net_pnl"] == pytest.approx(0.0)
    assert result["open_position_count"] == 0
    assert result["held_missing_closure_evidence_count"] == 1
    assert result["closure_accounting_status"] == "held_open_missing_closure_evidence"


def test_open_long_position_includes_realised_and_floating_swap(ledger_env):
    owner, bridge, _ = ledger_env
    position = {
        "ticket": "7005", "position_id": "7005", "symbol": "EURUSD",
        "type": "BUY", "volume": 0.06, "price_open": 1.1000,
        "profit": 1.25, "swap": -0.03, "magic": owner["magic_number"],
        "comment": owner["comment_tag"] + ":abcdef012345",
    }
    bridge = {**bridge, "positions": [position]}
    deals = [
        _owned_deal(owner, "7005", "IN", volume=0.10, commission=-0.20),
        _owned_deal(owner, "7005", "OUT", volume=0.04, profit=0.80,
                    commission=-0.08, swap=-0.02, fee=-0.01),
    ]
    ownership.reconcile_long_position_ledger(
        "profile-ledger", bridge, deals, deals_complete=True, positions_complete=True,
    )
    with ownership.get_connection() as db:
        row = db.execute(
            "SELECT swap,net_pnl FROM long_trading_position_ledger WHERE position_ticket='7005'"
        ).fetchone()
    assert row["swap"] == pytest.approx(-0.05)
    assert row["net_pnl"] == pytest.approx(1.71)


@pytest.mark.parametrize("bad_volume", [0, -0.1, float("nan"), float("inf")])
def test_owned_long_deal_rejects_invalid_volume(ledger_env, bad_volume):
    owner, bridge, _ = ledger_env
    deal = _owned_deal(owner, "7006", "OUT", volume=bad_volume, profit=1.0)
    with pytest.raises(ValueError, match="volume must be finite and positive"):
        ownership.reconcile_long_position_ledger(
            "profile-ledger", bridge, [deal], deals_complete=True, positions_complete=True,
        )


def test_owned_long_deal_history_rejects_duplicate_deal_ticket(ledger_env):
    owner, bridge, _ = ledger_env
    deal = _owned_deal(owner, "7007", "OUT", profit=1.0)
    with pytest.raises(ValueError, match="missing or duplicate deal ticket"):
        ownership.reconcile_long_position_ledger(
            "profile-ledger", bridge, [deal, dict(deal)], deals_complete=True, positions_complete=True,
        )


def test_owned_long_open_position_rejects_non_finite_floating_pnl(ledger_env):
    owner, bridge, _ = ledger_env
    position = {
        "ticket": "7008", "position_id": "7008", "symbol": "EURUSD",
        "type": "BUY", "volume": 0.10, "price_open": 1.1000,
        "profit": float("nan"), "swap": 0.0, "magic": owner["magic_number"],
        "comment": owner["comment_tag"] + ":abcdef012345",
    }
    bridge = {**bridge, "positions": [position]}
    with pytest.raises(ValueError, match="finite P/L"):
        ownership.reconcile_long_position_ledger(
            "profile-ledger", bridge, [], deals_complete=True, positions_complete=True,
        )



def test_partial_exit_volume_cannot_mark_long_ledger_closed(ledger_env):
    owner, bridge, connect = ledger_env
    _insert_open_ledger(connect, owner, "7010")
    result = ownership.reconcile_long_position_ledger(
        "profile-ledger", bridge,
        [
            _owned_deal(owner, "7010", "IN", volume=0.10),
            _owned_deal(owner, "7010", "OUT", volume=0.04, profit=1.0),
        ],
        deals_complete=True, positions_complete=True,
    )
    with connect() as db:
        row = db.execute(
            "SELECT status,volume FROM long_trading_position_ledger WHERE position_ticket='7010'"
        ).fetchone()
    assert row["status"] == "OPEN"
    assert row["volume"] == pytest.approx(0.10)
    assert result["held_partial_closure_count"] == 1
    assert result["closure_accounting_status"] == "held_open_insufficient_exit_volume"


def test_cumulative_partial_exits_can_confirm_full_close_against_remaining_volume(ledger_env):
    owner, bridge, connect = ledger_env
    _insert_open_ledger(connect, owner, "7011")
    with connect() as db:
        db.execute(
            "UPDATE long_trading_position_ledger SET volume=0.06 WHERE position_ticket='7011'"
        )
    opening = _owned_deal(owner, "7011", "IN", volume=0.10)
    partial = _owned_deal(owner, "7011", "OUT", volume=0.04, profit=0.5)
    final_exit = _owned_deal(owner, "7011", "OUT", volume=0.06, profit=0.8)
    final_exit["ticket"] = "deal-7011-OUT-final"
    result = ownership.reconcile_long_position_ledger(
        "profile-ledger", bridge, [opening, partial, final_exit],
        deals_complete=True, positions_complete=True,
    )
    with connect() as db:
        row = db.execute(
            "SELECT status FROM long_trading_position_ledger WHERE position_ticket='7011'"
        ).fetchone()
    assert row["status"] == "CLOSED"
    assert result["held_partial_closure_count"] == 0


def test_cumulative_partial_exits_do_not_close_against_remaining_volume(ledger_env):
    """Earlier partial exits must not be counted twice against the reduced open volume."""
    owner, bridge, connect = ledger_env
    _insert_open_ledger(connect, owner, "7012")
    first_position = {
        "ticket": "7012", "position_id": "7012", "symbol": "EURUSD",
        "type": "BUY", "volume": 0.06, "price_open": 1.1000,
        "profit": 0.0, "swap": 0.0, "magic": owner["magic_number"],
        "comment": owner["comment_tag"] + ":abcdef012345",
    }
    first_history = [
        _owned_deal(owner, "7012", "IN", volume=0.10),
        _owned_deal(owner, "7012", "OUT", volume=0.04, profit=0.5),
    ]
    ownership.reconcile_long_position_ledger(
        "profile-ledger", {**bridge, "positions": [first_position]},
        first_history, deals_complete=True, positions_complete=True,
    )

    second_exit = _owned_deal(owner, "7012", "OUT", volume=0.02, profit=0.2)
    second_exit["ticket"] = "deal-7012-OUT-second"
    result = ownership.reconcile_long_position_ledger(
        "profile-ledger", bridge, first_history + [second_exit],
        deals_complete=True, positions_complete=True,
    )
    with connect() as db:
        row = db.execute(
            "SELECT status,volume FROM long_trading_position_ledger WHERE position_ticket='7012'"
        ).fetchone()
    assert row["status"] == "OPEN"
    assert row["volume"] == pytest.approx(0.06)
    assert result["held_partial_closure_count"] == 1
    assert result["closure_accounting_status"] == "held_open_insufficient_exit_volume"



def test_late_broker_deal_revision_reconciles_already_closed_pnl(ledger_env):
    owner, bridge, connect = ledger_env
    _insert_open_ledger(connect, owner, "7022")
    opening = _owned_deal(owner, "7022", "IN", commission=-0.10)
    closing = _owned_deal(owner, "7022", "OUT", profit=1.50, commission=-0.15)
    first = ownership.reconcile_long_position_ledger(
        "profile-ledger", bridge, [opening, closing], deals_complete=True, positions_complete=True,
    )
    assert first["closure_accounting_status"] == "complete"
    with connect() as db:
        before = db.execute(
            "SELECT status,net_pnl FROM long_trading_position_ledger WHERE position_ticket='7022'"
        ).fetchone()
    assert before["status"] == "CLOSED"
    assert before["net_pnl"] == pytest.approx(1.25)

    # The broker later enriches the same deal ticket with its final commission.
    corrected_closing = {**closing, "commission": -0.30}
    second = ownership.reconcile_long_position_ledger(
        "profile-ledger", bridge, [opening, corrected_closing], deals_complete=True, positions_complete=True,
    )
    with connect() as db:
        after = db.execute(
            "SELECT status,commission,net_pnl FROM long_trading_position_ledger WHERE position_ticket='7022'"
        ).fetchone()
    assert after["status"] == "CLOSED"
    assert after["commission"] == pytest.approx(-0.40)
    assert after["net_pnl"] == pytest.approx(1.10)
    assert second["reconciled_closed_late_update_count"] == 1


def test_closed_ledger_flags_late_history_that_no_longer_proves_flat(ledger_env):
    owner, bridge, connect = ledger_env
    _insert_open_ledger(connect, owner, "7023")
    opening = _owned_deal(owner, "7023", "IN", volume=0.10)
    closing = _owned_deal(owner, "7023", "OUT", volume=0.10, profit=1.0)
    ownership.reconcile_long_position_ledger(
        "profile-ledger", bridge, [opening, closing], deals_complete=True, positions_complete=True,
    )
    late_reversal = _owned_deal(
        owner, "7023", "INOUT", volume=0.20, direction="SELL",
    )
    late_reversal["ticket"] = "deal-7023-late-reversal"
    result = ownership.reconcile_long_position_ledger(
        "profile-ledger", bridge, [opening, closing, late_reversal],
        deals_complete=True, positions_complete=True,
    )
    with connect() as db:
        row = db.execute(
            "SELECT status,net_pnl FROM long_trading_position_ledger WHERE position_ticket='7023'"
        ).fetchone()
    # Do not rewrite a closed ledger row from contradictory evidence. Surface
    # the conflict for review rather than silently accepting stale accounting.
    assert row["status"] == "CLOSED"
    assert row["net_pnl"] == pytest.approx(1.0)
    assert result["held_closed_late_update_count"] == 1
    assert result["closure_accounting_status"] == "held_closed_late_deal_evidence_requires_review"


def test_netting_reversal_replays_directional_residual_and_confirms_close(ledger_env):
    owner, bridge, connect = ledger_env
    _insert_open_ledger(connect, owner, "7020")
    deals = [
        _owned_deal(owner, "7020", "IN", volume=0.10, direction="BUY"),
        _owned_deal(owner, "7020", "INOUT", volume=0.15, profit=1.20, direction="SELL"),
        _owned_deal(owner, "7020", "OUT", volume=0.05, profit=0.40, direction="BUY"),
    ]
    result = ownership.reconcile_long_position_ledger(
        "profile-ledger", bridge, deals, deals_complete=True, positions_complete=True,
    )
    with connect() as db:
        row = db.execute(
            "SELECT status FROM long_trading_position_ledger WHERE position_ticket='7020'"
        ).fetchone()
    assert row["status"] == "CLOSED"
    assert result["held_partial_closure_count"] == 0
    assert result["closure_accounting_status"] == "complete"


def test_netting_reversal_with_residual_opposite_exposure_stays_open(ledger_env):
    owner, bridge, connect = ledger_env
    _insert_open_ledger(connect, owner, "7021")
    deals = [
        _owned_deal(owner, "7021", "IN", volume=0.10, direction="BUY"),
        _owned_deal(owner, "7021", "INOUT", volume=0.15, direction="SELL"),
    ]
    result = ownership.reconcile_long_position_ledger(
        "profile-ledger", bridge, deals, deals_complete=True, positions_complete=True,
    )
    with connect() as db:
        row = db.execute(
            "SELECT status FROM long_trading_position_ledger WHERE position_ticket='7021'"
        ).fetchone()
    assert row["status"] == "OPEN"
    assert result["held_partial_closure_count"] == 1
    assert result["closure_accounting_status"] == "held_open_netting_reversal_requires_review"


def test_long_ledger_reconciliation_is_order_independent_and_replay_safe(ledger_env):
    owner, bridge, connect = ledger_env
    _insert_open_ledger(connect, owner, "7024")
    # A complete snapshot must confirm the residual 0.06-lot position after
    # the broker reports a 0.04-lot partial exit from the original 0.10 lot.
    position = {
        "ticket": "7024", "position_id": "7024", "symbol": "EURUSD",
        "type": "BUY", "volume": 0.06, "price_open": 1.1000,
        "profit": 0.0, "swap": 0.0, "magic": owner["magic_number"],
        "comment": owner["comment_tag"] + ":abcdef012345",
    }
    bridge = {**bridge, "positions": [position]}
    deals = [
        _owned_deal(owner, "7024", "IN", volume=0.10, commission=-0.10),
        _owned_deal(owner, "7024", "OUT", volume=0.04, profit=0.60, commission=-0.04),
    ]
    deals[0]["time_msc"] = 1000
    deals[1]["time_msc"] = 2000

    # The ledger uses broker deal facts, not the order in which pages arrived.
    first = ownership.reconcile_long_position_ledger(
        "profile-ledger", bridge, deals, deals_complete=True, positions_complete=True,
    )
    reordered = ownership.reconcile_long_position_ledger(
        "profile-ledger", bridge, list(reversed(deals)), deals_complete=True, positions_complete=True,
    )
    with connect() as db:
        row = db.execute(
            """SELECT status,volume,gross_pnl,commission,net_pnl
               FROM long_trading_position_ledger WHERE position_ticket='7024'"""
        ).fetchone()
    assert row["status"] == "OPEN"
    assert row["volume"] == pytest.approx(0.06)
    assert row["gross_pnl"] == pytest.approx(0.60)
    assert row["commission"] == pytest.approx(-0.14)
    assert row["net_pnl"] == pytest.approx(0.46)
    assert first["position_ledger"] == reordered["position_ledger"]

    # Replaying an identical broker history must not double-count P/L or costs.
    ownership.reconcile_long_position_ledger(
        "profile-ledger", bridge, deals, deals_complete=True, positions_complete=True,
    )
    with connect() as db:
        replayed = db.execute(
            """SELECT gross_pnl,commission,swap,fees,net_pnl
               FROM long_trading_position_ledger WHERE position_ticket='7024'"""
        ).fetchone()
    assert replayed["gross_pnl"] == pytest.approx(0.60)
    assert replayed["commission"] == pytest.approx(-0.14)
    assert replayed["net_pnl"] == pytest.approx(0.46)



def test_netting_reversal_position_snapshot_tracks_opposite_residual(ledger_env):
    owner, bridge, connect = ledger_env
    _insert_open_ledger(connect, owner, "7025")
    residual_position = {
        # MT5's current position ticket may differ from its stable identifier.
        "ticket": "99025", "position_id": "7025", "symbol": "EURUSD",
        "type": "SELL", "volume": 0.05, "price_open": 1.1010,
        "profit": 0.25, "swap": -0.01, "magic": owner["magic_number"],
        "comment": owner["comment_tag"] + ":abcdef012345",
    }
    deals = [
        _owned_deal(owner, "7025", "IN", volume=0.10, direction="BUY"),
        _owned_deal(owner, "7025", "INOUT", volume=0.15, direction="SELL"),
    ]
    result = ownership.reconcile_long_position_ledger(
        "profile-ledger", {**bridge, "positions": [residual_position]},
        deals, deals_complete=True, positions_complete=True,
    )
    with connect() as db:
        row = db.execute(
            "SELECT status,direction,volume,gross_pnl,swap FROM long_trading_position_ledger "
            "WHERE position_ticket='7025'"
        ).fetchone()
    assert row["status"] == "OPEN"
    assert row["direction"] == "SELL"
    assert row["volume"] == pytest.approx(0.05)
    assert row["gross_pnl"] == pytest.approx(0.25)
    assert row["swap"] == pytest.approx(-0.01)
    assert result["open_position_count"] == 1


def test_hedging_close_by_reconciles_both_position_legs_independently(ledger_env):
    owner, bridge, connect = ledger_env
    _insert_open_ledger(connect, owner, "7026-buy")
    with connect() as db:
        db.execute(
            """INSERT INTO long_trading_position_ledger
            (profile_id,broker,broker_account_id,server_name,position_ticket,symbol,
             direction,volume,entry_price,status,opened_at,last_reconciled_at)
            VALUES (?,?,?,?,?,?,?,?,?,'OPEN','2026-12-12T00:00:00+00:00',
                    '2026-12-12T00:00:00+00:00')""",
            ("profile-ledger", owner["broker"], owner["broker_account_id"],
             owner["server_name"], "7026-sell", "EURUSD", "SELL", 0.10, 1.1010),
        )

    buy_open = _owned_deal(
        owner, "7026-buy", "IN", volume=0.10, direction="BUY",
        commission=-0.10,
    )
    sell_open = _owned_deal(
        owner, "7026-sell", "IN", volume=0.10, direction="SELL",
        commission=-0.10,
    )
    buy_close_by = _owned_deal(
        owner, "7026-buy", "OUT_BY", volume=0.10, direction="SELL",
        profit=0.40, commission=-0.05,
    )
    sell_close_by = _owned_deal(
        owner, "7026-sell", "OUT_BY", volume=0.10, direction="BUY",
        profit=0.20, commission=-0.05,
    )
    result = ownership.reconcile_long_position_ledger(
        "profile-ledger", bridge,
        [sell_close_by, buy_open, buy_close_by, sell_open],
        deals_complete=True, positions_complete=True,
    )
    with connect() as db:
        rows = db.execute(
            "SELECT position_ticket,status,net_pnl FROM long_trading_position_ledger "
            "WHERE position_ticket IN ('7026-buy','7026-sell') ORDER BY position_ticket"
        ).fetchall()
    assert [(row["position_ticket"], row["status"]) for row in rows] == [
        ("7026-buy", "CLOSED"), ("7026-sell", "CLOSED")
    ]
    assert [row["net_pnl"] for row in rows] == pytest.approx([0.25, 0.05])
    assert result["held_partial_closure_count"] == 0
    assert result["closure_accounting_status"] == "complete"

def test_owned_position_snapshot_rejects_duplicate_stable_position_identifiers(ledger_env):
    owner, bridge, _ = ledger_env
    first = {
        "ticket": "99031", "position_id": "7031", "symbol": "EURUSD",
        "type": "BUY", "volume": 0.10, "price_open": 1.1000,
        "profit": 0.0, "swap": 0.0, "magic": owner["magic_number"],
        "comment": owner["comment_tag"] + ":first",
    }
    second = {
        **first, "ticket": "99032", "comment": owner["comment_tag"] + ":second",
    }
    with pytest.raises(ValueError, match="duplicate stable position identifiers"):
        ownership.identify_long_positions(
            "profile-ledger", {**bridge, "positions": [first, second]},
        )




def test_owned_long_position_requires_stable_position_identifier(ledger_env):
    owner, bridge, _ = ledger_env
    position = {
        "ticket": "99041", "symbol": "EURUSD", "type": "BUY",
        "volume": 0.10, "price_open": 1.1000, "profit": 0.0, "swap": 0.0,
        "magic": owner["magic_number"],
        "comment": owner["comment_tag"] + ":stable-id-missing",
    }
    with pytest.raises(ValueError, match="missing its stable position identifier"):
        ownership.identify_long_positions(
            "profile-ledger", {**bridge, "positions": [position]},
        )



def test_long_ownership_treats_mt5_server_name_case_insensitively(ledger_env):
    owner, bridge, _ = ledger_env
    # MT5 server identifiers are semantically case-insensitive. A case-only
    # difference must not break reconciliation for the same bound account.
    lower_case_server = {**bridge, "server": bridge["server"].lower()}
    result = ownership.identify_long_positions(
        "profile-ledger", lower_case_server,
    )
    assert result["ownership_verified"] is True
    assert result["ownership"]["server_name"] == "Headway-Demo"



def test_long_ledger_rejects_unverified_deal_history_by_default(ledger_env):
    owner, bridge, _ = ledger_env
    with pytest.raises(ValueError, match="explicitly complete broker deal history"):
        ownership.reconcile_long_position_ledger(
            "profile-ledger", bridge, [], positions_complete=True,
        )


def test_position_snapshot_completeness_defaults_closed_for_closure_decisions(ledger_env):
    """Omitting completeness metadata must never permit absence-based closure."""
    owner, bridge, connect = ledger_env
    _insert_open_ledger(connect, owner, "7099")
    result = ownership.reconcile_long_position_ledger(
        "profile-ledger", bridge, [], deals_complete=True,
    )
    with connect() as db:
        row = db.execute(
            "SELECT status FROM long_trading_position_ledger WHERE position_ticket='7099'"
        ).fetchone()
    assert row["status"] == "OPEN"
    assert result["positions_complete"] is False
    assert result["closure_accounting_status"] == "held_open_incomplete_position_snapshot"


def test_legacy_ticket_key_is_not_assumed_to_be_stable_position_identifier(ledger_env):
    """A legacy ticket-keyed row must remain unresolved after MT5 ticket migration."""
    owner, bridge, connect = ledger_env
    # Older ledger versions could persist the mutable current ticket. The stable
    # POSITION_IDENTIFIER and current ticket are deliberately different here.
    _insert_open_ledger(connect, owner, "99027")
    current_position = {
        "ticket": "99028", "position_id": "7027", "symbol": "EURUSD",
        "type": "BUY", "volume": 0.08, "price_open": 1.1000,
        "profit": 0.25, "swap": -0.01, "magic": owner["magic_number"],
        "comment": owner["comment_tag"] + ":abcdef012345",
    }
    deals = [
        _owned_deal(owner, "7027", "IN", volume=0.10),
        _owned_deal(owner, "7027", "OUT", volume=0.02, direction="SELL", profit=0.20),
    ]
    result = ownership.reconcile_long_position_ledger(
        "profile-ledger", {**bridge, "positions": [current_position]}, deals,
        deals_complete=True, positions_complete=True,
    )
    with connect() as db:
        rows = db.execute(
            "SELECT position_ticket,status FROM long_trading_position_ledger "
            "WHERE position_ticket IN ('99027','7027') ORDER BY position_ticket"
        ).fetchall()
    assert [(row["position_ticket"], row["status"]) for row in rows] == [
        ("7027", "OPEN"), ("99027", "OPEN")
    ]
    assert result["held_missing_closure_evidence_count"] == 1
    assert result["closure_accounting_status"] == "held_open_missing_closure_evidence"

from app.api import feed_routes, live_routes


def test_feed_status_passes_exact_source_filter(monkeypatch):
    captured = {}
    monkeypatch.setattr(feed_routes, "get_feed_summary", lambda: {"tracked_feeds": 1})

    def fake_latest(symbol=None, timeframe=None, provider=None, source=None):
        captured.update({"symbol": symbol, "timeframe": timeframe, "provider": provider, "source": source})
        return [{"provider": "mt5_ea", "symbol": symbol, "timeframe": timeframe, "status": "failed"}]

    monkeypatch.setattr(feed_routes, "get_latest_feed_status", fake_latest)
    result = feed_routes.feed_status(
        symbol="XAUUSD",
        timeframe="M1",
        source="mt5_ea:headway:6475712",
    )

    assert captured == {
        "symbol": "XAUUSD",
        "timeframe": "M1",
        "provider": None,
        "source": "mt5_ea:headway:6475712",
    }
    assert result["source_filter"] == "mt5_ea:headway:6475712"
    assert result["feeds"][0]["status"] == "failed"



def test_recovery_owner_uses_quick_when_long_is_not_configured():
    owner, ready = feed_routes._active_recovery_owner(
        {"enabled": False, "configured_enabled": False},
        {"long_trading_required": False},
        quick_ready=True,
        long_ready=True,
    )
    assert owner == "QUICK"
    assert ready is True


def test_recovery_owner_uses_long_when_long_is_configured():
    owner, ready = feed_routes._active_recovery_owner(
        {"enabled": True, "configured_enabled": True},
        {"long_trading_required": True},
        quick_ready=True,
        long_ready=False,
    )
    assert owner == "LONG"
    assert ready is False


def test_recovery_owner_does_not_fall_back_to_quick_when_long_is_temporarily_paused():
    owner, ready = feed_routes._active_recovery_owner(
        {"enabled": False, "configured_enabled": True},
        {"long_trading_required": True},
        quick_ready=True,
        long_ready=False,
    )
    assert owner == "LONG"
    assert ready is False



def test_recovery_owner_preserves_long_when_disabled_positions_still_require_management():
    owner, ready = feed_routes._active_recovery_owner(
        {"enabled": False, "configured_enabled": False},
        {"long_trading_required": True},
        quick_ready=True,
        long_ready=False,
    )
    assert owner == "LONG"
    assert ready is False


def test_recovery_owner_blocks_when_quick_is_unreconciled_even_if_long_is_ready():
    owner, ready = feed_routes._active_recovery_owner(
        {"enabled": True, "configured_enabled": True},
        {"long_trading_required": True},
        quick_ready=False,
        long_ready=True,
    )
    assert owner == "LONG"
    assert ready is False


def test_live_recovery_requirements_keep_quick_and_long_ledgers_independent():
    requirements = live_routes.recovery_owner_requirements(
        long_required=True,
        quick_ready=False,
        long_ready=True,
    )
    assert requirements["active_strategy_owner"] == "LONG"
    assert requirements["active_owner_reconciliation_ready"] is False
    assert requirements["quick_reconciliation_required"] is True
    assert requirements["long_reconciliation_required"] is True


def test_live_recovery_requires_long_ledger_when_quick_is_ready():
    requirements = live_routes.recovery_owner_requirements(
        long_required=True,
        quick_ready=True,
        long_ready=False,
    )
    assert requirements["active_owner_reconciliation_ready"] is False


def test_quick_only_recovery_does_not_require_inactive_long_ledger():
    owner, ready = feed_routes._active_recovery_owner(
        {"enabled": False, "configured_enabled": False},
        {"long_trading_required": False},
        quick_ready=True,
        long_ready=False,
    )
    assert owner == "QUICK"
    assert ready is True


def test_live_quick_only_recovery_does_not_require_inactive_long_ledger():
    requirements = live_routes.recovery_owner_requirements(
        long_required=False,
        quick_ready=True,
        long_ready=False,
    )
    assert requirements["active_owner_reconciliation_ready"] is True
    assert requirements["quick_reconciliation_required"] is True
    assert requirements["long_reconciliation_required"] is False

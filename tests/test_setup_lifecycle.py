import pytest

from app.services import setup_lifecycle


@pytest.fixture
def lifecycle_database(tmp_path, monkeypatch):
    database = tmp_path / "setup-lifecycle.db"

    monkeypatch.setattr(
        setup_lifecycle,
        "DB_PATH",
        database,
    )

    setup_lifecycle.initialise_setup_lifecycle()
    return database


def register_setup(setup_id="setup-001", direction="BUY"):
    return setup_lifecycle.create_setup(
        setup_id=setup_id,
        symbol="EURUSD",
        timeframe="H1",
        direction=direction,
        setup_data={
            "entry_price": 1.085,
            "stop_loss": 1.080,
            "status": "PENDING",
            "strategy_version": "1.0.0",
        },
    )


def test_create_setup_records_initial_event(lifecycle_database):
    setup = register_setup()

    assert setup["setup_id"] == "setup-001"
    assert setup["status"] == "PENDING"

    events = setup_lifecycle.setup_events("setup-001")

    assert len(events) == 1
    assert events[0]["previous_status"] is None
    assert events[0]["new_status"] == "PENDING"


def test_transition_records_previous_and_new_status(
    lifecycle_database,
):
    register_setup()

    updated = setup_lifecycle.transition_setup(
        "setup-001",
        "ACTIVE",
        "Research conditions remain valid.",
    )

    assert updated["status"] == "ACTIVE"

    events = setup_lifecycle.setup_events("setup-001")

    assert len(events) == 2
    assert events[-1]["previous_status"] == "PENDING"
    assert events[-1]["new_status"] == "ACTIVE"
    assert events[-1]["reason"] == (
        "Research conditions remain valid."
    )


def test_active_setup_can_be_completed(lifecycle_database):
    register_setup()

    setup_lifecycle.transition_setup(
        "setup-001",
        "ACTIVE",
        "Conditions confirmed for research tracking.",
    )

    result = setup_lifecycle.transition_setup(
        "setup-001",
        "COMPLETED",
        "Research observation completed.",
    )

    assert result["status"] == "COMPLETED"


def test_terminal_setup_cannot_be_reopened(lifecycle_database):
    register_setup()

    setup_lifecycle.transition_setup(
        "setup-001",
        "INVALIDATED",
        "Research conditions no longer hold.",
    )

    with pytest.raises(ValueError):
        setup_lifecycle.transition_setup(
            "setup-001",
            "ACTIVE",
            "Attempt to reopen terminal record.",
        )


def test_wait_candidate_cannot_enter_setup_catalogue(lifecycle_database):
    with pytest.raises(ValueError, match="Only actionable BUY or SELL"):
        register_setup(direction="WAIT")


def test_transition_requires_reason(lifecycle_database):
    register_setup()

    with pytest.raises(ValueError):
        setup_lifecycle.transition_setup(
            "setup-001",
            "ACTIVE",
            "   ",
        )


def test_unknown_setup_cannot_transition(lifecycle_database):
    with pytest.raises(ValueError, match="Setup not found"):
        setup_lifecycle.transition_setup(
            "missing-setup",
            "ACTIVE",
            "No record exists.",
        )


def test_duplicate_setup_does_not_duplicate_creation_event(
    lifecycle_database,
):
    first = register_setup()
    second = register_setup()

    assert first["setup_id"] == second["setup_id"]
    assert len(setup_lifecycle.setup_events("setup-001")) == 1


def test_unsupported_instrument_is_rejected(lifecycle_database):
    with pytest.raises(ValueError, match="Unsupported setup instrument"):
        setup_lifecycle.create_setup(
            setup_id="bad-symbol",
            symbol="GBPUSD",
            timeframe="H1",
            direction="BUY",
            setup_data={},
        )
        

def test_expired_and_wait_records_are_deleted_immediately(lifecycle_database):
    from datetime import datetime, timedelta, timezone
    import sqlite3

    register_setup(setup_id="expired-setup")
    now = datetime.now(timezone.utc)
    with sqlite3.connect(lifecycle_database) as conn:
        conn.execute("CREATE TABLE kitt_research_setups (id TEXT PRIMARY KEY, status TEXT, expires_at TEXT)")
        conn.execute("INSERT INTO kitt_research_setups VALUES (?, ?, ?)", ("expired-setup", "PENDING", (now - timedelta(seconds=1)).isoformat()))
        conn.execute("INSERT INTO kitt_research_setups VALUES (?, ?, ?)", ("wait-setup", "WAIT", (now + timedelta(hours=1)).isoformat()))
        conn.execute("""
            INSERT INTO kitt_setup_lifecycle
            (setup_id, symbol, timeframe, direction, status, setup_json, created_at, updated_at)
            VALUES ('wait-setup', 'EURUSD', 'H1', 'WAIT', 'WAIT', '{}', ?, ?)
        """, (now.isoformat(), now.isoformat()))
    removed = setup_lifecycle.expire_generated_setups(now.isoformat())
    assert removed == 2
    assert setup_lifecycle.get_setup("expired-setup") is None
    assert setup_lifecycle.get_setup("wait-setup") is None
    assert setup_lifecycle.setup_events("expired-setup")[-1]["new_status"] == "EXPIRED"
    assert setup_lifecycle.setup_events("wait-setup") == []

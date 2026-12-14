
import sqlite3

from app.services import setup_lifecycle


def prepare_database(path):
    setup_lifecycle.DB_PATH = path

    setup_lifecycle.initialise_setup_lifecycle()

    with sqlite3.connect(path) as conn:
        conn.execute("""
            CREATE TABLE kitt_research_setups (
                id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        conn.executemany("""
            INSERT INTO kitt_research_setups (
                id, status, expires_at, updated_at
            )
            VALUES (?, ?, ?, ?)
        """, [
            (
                "expired-pending",
                "PENDING",
                "2026-01-01T00:00:00+00:00",
                "2025-12-01T00:00:00+00:00",
            ),
            (
                "expired-wait",
                "WAIT",
                "2026-01-01T00:00:00+00:00",
                "2025-12-01T00:00:00+00:00",
            ),
            (
                "still-active",
                "ACTIVE",
                "2027-01-01T00:00:00+00:00",
                "2026-01-01T00:00:00+00:00",
            ),
        ])


def register_lifecycle_records():
    setup_lifecycle.create_setup(
        setup_id="expired-pending",
        symbol="EURUSD",
        timeframe="H1",
        direction="BUY",
        setup_data={"status": "PENDING"},
    )

    setup_lifecycle.create_setup(
        setup_id="still-active",
        symbol="EURUSD",
        timeframe="H4",
        direction="SELL",
        setup_data={"status": "ACTIVE"},
    )

    # Simulate a legacy WAIT row created by an older KITT version.
    import sqlite3
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(setup_lifecycle.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO kitt_setup_lifecycle
            (setup_id, symbol, timeframe, direction, status, setup_json, created_at, updated_at)
            VALUES ('expired-wait', 'XAUUSD', 'M15', 'WAIT', 'WAIT', '{}', ?, ?)
        """, (now, now))


def test_expiration_purges_both_catalogues_and_records_events(tmp_path):
    database = tmp_path / "expiration.db"

    prepare_database(database)
    register_lifecycle_records()

    count = setup_lifecycle.expire_generated_setups(
        "2026-06-01T00:00:00+00:00"
    )

    assert count == 2

    assert setup_lifecycle.get_setup("expired-pending") is None

    assert setup_lifecycle.get_setup("expired-wait") is None

    assert (
        setup_lifecycle.get_setup("still-active")["status"]
        == "ACTIVE"
    )

    with sqlite3.connect(database) as conn:
        rows = conn.execute("""
            SELECT id, status
            FROM kitt_research_setups
            ORDER BY id
        """).fetchall()

        events = conn.execute("""
            SELECT setup_id, previous_status, new_status
            FROM kitt_setup_events
            WHERE new_status = 'EXPIRED'
        """).fetchall()

    statuses = dict(rows)

    assert "expired-pending" not in statuses
    assert "expired-wait" not in statuses
    assert statuses["still-active"] == "ACTIVE"

    assert len(events) == 1
    assert events[0][0] == "expired-pending"
    assert events[0][2] == "EXPIRED"


def test_repeated_expiration_does_not_duplicate_events(tmp_path):
    database = tmp_path / "repeat-expiration.db"

    prepare_database(database)
    register_lifecycle_records()

    timestamp = "2026-06-01T00:00:00+00:00"

    first = setup_lifecycle.expire_generated_setups(timestamp)
    second = setup_lifecycle.expire_generated_setups(timestamp)

    assert first == 2
    assert second == 0

    events = setup_lifecycle.setup_events("expired-pending")

    expiration_events = [
        event
        for event in events
        if event["new_status"] == "EXPIRED"
    ]

    assert len(expiration_events) == 1
    assert setup_lifecycle.get_setup("expired-pending") is None

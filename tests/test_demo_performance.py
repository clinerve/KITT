import sqlite3

from app.services import demo_performance


def create_database(path):
    with sqlite3.connect(path) as db:
        db.execute(
            """
            CREATE TABLE kitt_demo_positions (
                id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL,
                symbol TEXT NOT NULL,
                direction TEXT NOT NULL,
                realised_pnl REAL,
                opened_at TEXT,
                closed_at TEXT,
                status TEXT NOT NULL
            )
            """
        )


def insert_trade(
    path,
    trade_id,
    symbol,
    direction,
    pnl,
    closed_at,
):
    with sqlite3.connect(path) as db:
        db.execute(
            """
            INSERT INTO kitt_demo_positions (
                id, account_id, symbol, direction,
                realised_pnl, opened_at, closed_at, status
            )
            VALUES (?, 'account-test', ?, ?, ?, ?, ?, 'CLOSED')
            """,
            (
                trade_id,
                symbol,
                direction,
                pnl,
                closed_at,
                closed_at,
            ),
        )


def test_empty_performance_report(tmp_path, monkeypatch):
    database = tmp_path / "performance.db"
    create_database(database)

    monkeypatch.setattr(
        demo_performance,
        "DATABASE_PATH",
        database,
    )

    result = demo_performance.performance_report("account-test")

    assert result["trade_count"] == 0
    assert result["metrics"]["expectancy"] == 0
    assert result["metrics"]["win_rate_percent"] == 0
    assert result["by_symbol"] == {}
    assert result["by_direction"] == {}


def test_performance_report_calculates_metrics_and_streaks(
    tmp_path,
    monkeypatch,
):
    database = tmp_path / "performance.db"
    create_database(database)

    monkeypatch.setattr(
        demo_performance,
        "DATABASE_PATH",
        database,
    )

    trades = [
        ("one", "EURUSD", "BUY", 10, "2026-01-01T00:00:00"),
        ("two", "EURUSD", "SELL", -4, "2026-01-02T00:00:00"),
        ("three", "XAUUSD", "BUY", 0, "2026-01-03T00:00:00"),
        ("four", "XAUUSD", "BUY", 6, "2026-01-04T00:00:00"),
        ("five", "EURUSD", "SELL", -12, "2026-01-05T00:00:00"),
    ]

    for trade in trades:
        insert_trade(database, *trade)

    result = demo_performance.performance_report("account-test")
    metrics = result["metrics"]

    assert result["trade_count"] == 5
    assert metrics["net_pnl"] == 0
    assert metrics["gross_profit"] == 16
    assert metrics["gross_loss"] == 16
    assert metrics["profit_factor"] == 1
    assert metrics["expectancy"] == 0
    assert metrics["average_win"] == 8
    assert metrics["average_loss"] == -8
    assert metrics["payoff_ratio"] == 1
    assert metrics["breakeven_trades"] == 1
    assert metrics["maximum_closed_trade_drawdown"] == 12
    assert metrics["longest_winning_streak"] == 1
    assert metrics["longest_losing_streak"] == 1

    assert result["by_symbol"]["EURUSD"]["trades"] == 3
    assert result["by_symbol"]["XAUUSD"]["trades"] == 2
    assert result["by_direction"]["BUY"]["trades"] == 3
    assert result["by_direction"]["SELL"]["trades"] == 2

    assert result["classification"] == "VIRTUAL_DEMO_PERFORMANCE"
    assert result["methodology"]["costs_included"] is False


def test_performance_report_rejects_empty_account_id():
    try:
        demo_performance.performance_report("")
    except ValueError as error:
        assert "account ID" in str(error)
    else:
        raise AssertionError("An empty account ID was accepted.")
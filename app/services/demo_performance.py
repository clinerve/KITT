from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DATABASE_PATH = ROOT / "storage" / "kitt.db"


def connect():
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)

    db = sqlite3.connect(
        str(DATABASE_PATH),
        timeout=20,
    )
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA busy_timeout=20000")
    return db


def _round(value: float, places: int = 2) -> float:
    return round(float(value), places)


def _streaks(values: list[float]) -> dict[str, int]:
    longest_winning = 0
    longest_losing = 0
    current_winning = 0
    current_losing = 0

    for value in values:
        if value > 0:
            current_winning += 1
            current_losing = 0
        elif value < 0:
            current_losing += 1
            current_winning = 0
        else:
            current_winning = 0
            current_losing = 0

        longest_winning = max(longest_winning, current_winning)
        longest_losing = max(longest_losing, current_losing)

    return {
        "longest_winning_streak": longest_winning,
        "longest_losing_streak": longest_losing,
    }


def _group_report(trades: list[dict[str, Any]], field: str):
    groups: dict[str, list[float]] = {}

    for trade in trades:
        key = str(trade.get(field) or "UNKNOWN")
        groups.setdefault(key, []).append(
            float(trade["realised_pnl"])
        )

    report = {}

    for key, values in groups.items():
        wins = [value for value in values if value > 0]
        losses = [value for value in values if value < 0]

        report[key] = {
            "trades": len(values),
            "wins": len(wins),
            "losses": len(losses),
            "breakeven": sum(value == 0 for value in values),
            "win_rate_percent": _round(
                len(wins) / len(values) * 100
            ),
            "net_pnl": _round(sum(values)),
            "average_trade": _round(
                sum(values) / len(values)
            ),
        }

    return report


def performance_report(account_id: str):
    if not isinstance(account_id, str) or not account_id.strip():
        raise ValueError("A valid demo account ID is required.")

    with connect() as db:
        rows = db.execute(
            """
            SELECT
                symbol,
                direction,
                realised_pnl,
                opened_at,
                closed_at
            FROM kitt_demo_positions
            WHERE account_id = ?
              AND status = 'CLOSED'
              AND realised_pnl IS NOT NULL
            ORDER BY closed_at ASC, id ASC
            """,
            (account_id,),
        ).fetchall()

    trades = [dict(row) for row in rows]
    pnls = [float(trade["realised_pnl"]) for trade in trades]

    winners = [value for value in pnls if value > 0]
    losers = [value for value in pnls if value < 0]
    breakeven = sum(value == 0 for value in pnls)

    gross_profit = sum(winners)
    gross_loss = abs(sum(losers))
    net_pnl = sum(pnls)

    average_win = (
        sum(winners) / len(winners)
        if winners else None
    )
    average_loss = (
        sum(losers) / len(losers)
        if losers else None
    )

    profit_factor = (
        gross_profit / gross_loss
        if gross_loss > 0 else None
    )

    payoff_ratio = (
        average_win / abs(average_loss)
        if average_win is not None
        and average_loss is not None
        and average_loss != 0
        else None
    )

    running = 0.0
    peak = 0.0
    max_drawdown = 0.0

    for pnl in pnls:
        running += pnl
        peak = max(peak, running)
        max_drawdown = max(max_drawdown, peak - running)

    metrics = {
        "win_rate_percent": _round(
            len(winners) / len(pnls) * 100
        ) if pnls else 0,
        "net_pnl": _round(net_pnl),
        "gross_profit": _round(gross_profit),
        "gross_loss": _round(gross_loss),
        "profit_factor": (
            _round(profit_factor, 3)
            if profit_factor is not None else None
        ),
        "average_trade": _round(
            net_pnl / len(pnls)
        ) if pnls else 0,
        "expectancy": _round(
            net_pnl / len(pnls)
        ) if pnls else 0,
        "average_win": (
            _round(average_win)
            if average_win is not None else None
        ),
        "average_loss": (
            _round(average_loss)
            if average_loss is not None else None
        ),
        "payoff_ratio": (
            _round(payoff_ratio, 3)
            if payoff_ratio is not None else None
        ),
        "best_trade": _round(max(pnls)) if pnls else None,
        "worst_trade": _round(min(pnls)) if pnls else None,
        "breakeven_trades": breakeven,
        "maximum_closed_trade_drawdown": _round(max_drawdown),
        **_streaks(pnls),
    }

    return {
        "account_id": account_id,
        "trade_count": len(trades),
        "metrics": metrics,
        "by_symbol": _group_report(trades, "symbol"),
        "by_direction": _group_report(trades, "direction"),
        "classification": "VIRTUAL_DEMO_PERFORMANCE",
        "methodology": {
            "source": "CLOSED_VIRTUAL_POSITIONS",
            "ordering": "closed_at_ascending",
            "drawdown_basis": "CUMULATIVE_REALIZED_PNL",
            "expectancy_basis": "AVERAGE_REALIZED_RESULT_PER_TRADE",
            "costs_included": False,
        },
    }

from __future__ import annotations

import sqlite3

from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DATABASE_PATH = ROOT / "storage" / "kitt.db"


def connect():
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)

    db = sqlite3.connect(
        str(DATABASE_PATH),
        timeout=20,
    )
    db.row_factory = sqlite3.Row
    return db


def performance_report(account_id: str):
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
            ORDER BY closed_at ASC
            """,
            (account_id,),
        ).fetchall()

    trades = [dict(row) for row in rows]

    if not trades:
        return {
            "account_id": account_id,
            "trade_count": 0,
            "message": "No closed demo positions are available.",
            "metrics": {
                "win_rate_percent": 0,
                "net_pnl": 0,
                "gross_profit": 0,
                "gross_loss": 0,
                "profit_factor": None,
                "average_trade": 0,
                "best_trade": None,
                "worst_trade": None,
                "maximum_closed_trade_drawdown": 0,
            },
            "by_symbol": {},
        }

    pnls = [
        float(trade["realised_pnl"])
        for trade in trades
    ]

    winners = [value for value in pnls if value > 0]
    losers = [value for value in pnls if value < 0]

    gross_profit = sum(winners)
    gross_loss = abs(sum(losers))
    net_pnl = sum(pnls)

    win_rate = len(winners) / len(trades) * 100

    profit_factor = (
        gross_profit / gross_loss
        if gross_loss > 0
        else None
    )

    running = 0.0
    peak = 0.0
    max_drawdown = 0.0

    for pnl in pnls:
        running += pnl
        peak = max(peak, running)

        drawdown = peak - running
        max_drawdown = max(max_drawdown, drawdown)

    by_symbol = {}

    for trade in trades:
        symbol = trade["symbol"]
        by_symbol.setdefault(symbol, [])
        by_symbol[symbol].append(
            float(trade["realised_pnl"])
        )

    symbol_report = {}

    for symbol, values in by_symbol.items():
        symbol_report[symbol] = {
            "trades": len(values),
            "net_pnl": round(sum(values), 2),
            "wins": sum(value > 0 for value in values),
            "losses": sum(value < 0 for value in values),
        }

    return {
        "account_id": account_id,
        "trade_count": len(trades),
        "metrics": {
            "win_rate_percent": round(win_rate, 2),
            "net_pnl": round(net_pnl, 2),
            "gross_profit": round(gross_profit, 2),
            "gross_loss": round(gross_loss, 2),
            "profit_factor": (
                round(profit_factor, 3)
                if profit_factor is not None
                else None
            ),
            "average_trade": round(
                net_pnl / len(trades),
                2,
            ),
            "best_trade": round(max(pnls), 2),
            "worst_trade": round(min(pnls), 2),
            "maximum_closed_trade_drawdown": round(
                max_drawdown,
                2,
            ),
        },
        "by_symbol": symbol_report,
        "classification": "VIRTUAL_DEMO_PERFORMANCE",
    }

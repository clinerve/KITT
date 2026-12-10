from math import isfinite


def calculate_performance(trades: list) -> dict:
    if not isinstance(trades, list):
        raise ValueError("Trades must be a list.")

    if not trades:
        return {
            "trade_count": 0,
            "winning_trades": 0,
            "losing_trades": 0,
            "win_rate": 0.0,
            "gross_pnl": 0.0,
            "total_costs": 0.0,
            "net_pnl": 0.0,
            "average_trade": 0.0,
            "profit_factor": None,
            "maximum_consecutive_losses": 0,
        }

    net_values = []
    gross_values = []
    cost_values = []

    for trade in trades:
        net = float(trade["net_pnl"])
        gross = float(trade["gross_pnl"])
        costs = float(trade["costs"])

        if not all(isfinite(value) for value in (net, gross, costs)):
            raise ValueError("Invalid trade performance data.")

        net_values.append(net)
        gross_values.append(gross)
        cost_values.append(costs)

    winners = [value for value in net_values if value > 0]
    losers = [value for value in net_values if value < 0]

    gross_profit = sum(winners)
    gross_loss = abs(sum(losers))

    profit_factor = (
        None if gross_loss == 0 else gross_profit / gross_loss
    )

    maximum_consecutive_losses = 0
    current_losses = 0

    for value in net_values:
        if value < 0:
            current_losses += 1
            maximum_consecutive_losses = max(
                maximum_consecutive_losses,
                current_losses,
            )
        else:
            current_losses = 0

    count = len(net_values)

    return {
        "trade_count": count,
        "winning_trades": len(winners),
        "losing_trades": len(losers),
        "win_rate": len(winners) / count * 100,
        "gross_pnl": sum(gross_values),
        "total_costs": sum(cost_values),
        "net_pnl": sum(net_values),
        "average_trade": sum(net_values) / count,
        "profit_factor": profit_factor,
        "maximum_consecutive_losses": maximum_consecutive_losses,
    }
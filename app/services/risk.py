
from app.intelligence.risk import evaluate_risk
from app.services.strategy import get_strategy_analysis


def get_risk_analysis(
    symbol: str,
    timeframe: str,
    limit: int = 500,
    source: str | None = None,
    daily_loss_r: float | None = None,
    drawdown_percent: float | None = None,
    open_risk_r: float | None = None,
) -> dict:

    strategy_result = get_strategy_analysis(
        symbol=symbol,
        timeframe=timeframe,
        limit=limit,
        source=source,
    )

    portfolio_state = {}

    if daily_loss_r is not None:
        portfolio_state["daily_loss_r"] = daily_loss_r

    if drawdown_percent is not None:
        portfolio_state["drawdown_percent"] = drawdown_percent

    if open_risk_r is not None:
        portfolio_state["open_risk_r"] = open_risk_r

    risk_result = evaluate_risk(
        strategy_result=strategy_result,
        portfolio_state=portfolio_state,
    )

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "strategy": strategy_result,
        "risk_assessment": risk_result,
    }

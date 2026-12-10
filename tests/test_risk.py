
from app.intelligence.risk import evaluate_risk


def valid_strategy():
    return {
        "status": "ready",
        "signal": "bullish_watch",
        "execution_enabled": False,
        "metrics": {
            "close": 1.1050,
            "ema20": 1.1040,
            "ema50": 1.1020,
            "rsi14": 60.0,
            "atr14": 0.0010,
            "atr_percent": 0.5,
        },
    }


def valid_portfolio():
    return {
        "daily_loss_r": 0.0,
        "drawdown_percent": 0.0,
        "open_risk_r": 0.0,
    }


def test_valid_research_assessment():
    result = evaluate_risk(
        valid_strategy(),
        valid_portfolio(),
    )

    assert result["decision"] == "approved_for_paper_research"


def test_no_signal_is_rejected():
    strategy = valid_strategy()
    strategy["signal"] = "no_signal"

    result = evaluate_risk(strategy, valid_portfolio())

    assert result["decision"] == "rejected"


def test_high_volatility_is_rejected():
    strategy = valid_strategy()
    strategy["metrics"]["atr_percent"] = 3.0

    result = evaluate_risk(strategy, valid_portfolio())

    assert "volatility_within_limit" in result["rejected_checks"]


def test_daily_loss_limit_is_enforced():
    portfolio = valid_portfolio()
    portfolio["daily_loss_r"] = 3.0

    result = evaluate_risk(valid_strategy(), portfolio)

    assert result["decision"] == "rejected"


def test_drawdown_limit_is_enforced():
    portfolio = valid_portfolio()
    portfolio["drawdown_percent"] = 10.0

    result = evaluate_risk(valid_strategy(), portfolio)

    assert result["decision"] == "rejected"


def test_open_risk_limit_is_enforced():
    portfolio = valid_portfolio()
    portfolio["open_risk_r"] = 3.0

    result = evaluate_risk(valid_strategy(), portfolio)

    assert result["decision"] == "rejected"


def test_invalid_volatility_data_is_rejected():
    strategy = valid_strategy()
    strategy["metrics"]["atr_percent"] = None

    result = evaluate_risk(strategy, valid_portfolio())

    assert result["decision"] == "rejected"


def test_execution_is_never_enabled():
    result = evaluate_risk(
        valid_strategy(),
        valid_portfolio(),
    )

    assert result["execution_enabled"] is False


def test_invalid_portfolio_data_is_rejected():
    portfolio = valid_portfolio()
    portfolio["daily_loss_r"] = -1

    result = evaluate_risk(valid_strategy(), portfolio)

    assert result["decision"] == "rejected"


def test_missing_portfolio_data_is_rejected():
    result = evaluate_risk(valid_strategy())

    assert result["decision"] == "rejected"
    assert "portfolio_data_supplied" in result["rejected_checks"]


def test_incomplete_portfolio_data_is_rejected():
    result = evaluate_risk(
        valid_strategy(),
        {"daily_loss_r": 0},
    )

    assert result["decision"] == "rejected"


def test_malformed_strategy_is_rejected():
    result = evaluate_risk(None, valid_portfolio())

    assert result["decision"] == "rejected"


def test_malformed_metrics_are_rejected():
    strategy = valid_strategy()
    strategy["metrics"] = None

    result = evaluate_risk(strategy, valid_portfolio())

    assert result["decision"] == "rejected"


def test_boolean_portfolio_values_are_rejected():
    portfolio = valid_portfolio()
    portfolio["daily_loss_r"] = True

    result = evaluate_risk(valid_strategy(), portfolio)

    assert result["decision"] == "rejected"

from app.execution import configuration as execution_configuration
from app.main import app
from app.services import trading_control


def test_primary_product_api_routes_are_registered():
    paths = set(app.openapi()["paths"])

    required = {
        "/status",
        "/dashboard-api/overview",
        "/feed-api/providers",
        "/feed-api/ingest",
        "/feed-api/snapshot/{symbol}/{timeframe}",
        "/research-api/cycle/{symbol}/{timeframe}",
        "/research-api/cycles",
        "/setup-api/",
        "/demo-api/accounts/current",
        "/demo-api/accounts",
        "/control-api/mode",
        "/runtime-api/health",
        "/activity-api/events",
        "/research/backtests/run",
        "/research/backtests/history",
        "/research/backtests/{backtest_id}",
    }

    assert required.issubset(paths)


def test_broker_execution_is_not_an_available_operating_mode():
    assert execution_configuration.LIVE_EXECUTION_ENABLED is False
    assert "REAL" not in trading_control.VALID_MODES
    assert trading_control.VALID_MODES == {
        "MONITOR_ONLY",
        "AUTONOMOUS_DEMO",
    }

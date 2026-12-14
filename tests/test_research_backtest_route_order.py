from app.api.routes import router


def test_research_backtest_static_routes_precede_dynamic_backtest_detail():
    route_positions = {
        (route.path, method): index
        for index, route in enumerate(router.routes)
        for method in (route.methods or set())
    }

    dynamic_detail = route_positions[
        ("/research/backtests/{backtest_id}", "GET")
    ]
    research_history = route_positions[
        ("/research/backtests/research-runs", "GET")
    ]
    research_detail = route_positions[
        ("/research/backtests/research-runs/{research_run_id}", "GET")
    ]

    assert research_history < dynamic_detail
    assert research_detail < dynamic_detail

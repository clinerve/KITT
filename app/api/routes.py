from fastapi import (
    APIRouter,
    UploadFile,
    File,
    HTTPException,
    Query,
    Body,
)

from app.core.config import settings
from app.services.strategy import get_strategy_analysis
from app.services.health import get_system_health

from app.db.database import (
    get_database_health,
    get_database_summary,
    record_risk_assessment,
    get_risk_assessment_history,
)

from app.services.market_data import (
    import_market_csv,
    get_market_data,
    get_market_data_summary,
)

from app.services.intelligence import run_market_analysis

from app.services.risk import get_risk_analysis
from app.services.execution import (
    simulate_historical_order,
    get_execution_orders,
    get_execution_positions,
    get_execution_trades,
    get_execution_performance,
)

from app.execution.position_advancer import advance_open_positions
from app.services.learning import (
    record_unobserved_trades,
    record_unobserved_demo_positions,
    get_learning_summary,
)

from app.services.feedback import (
    generate_strategy_feedback,
    get_feedback_history,
    get_feedback_report,
)

from app.services.walk_forward import (
    run_walk_forward_validation,
    get_walk_forward_history,
    get_walk_forward_report,
)

from app.services.research import (
    create_strategy_candidate,
    get_strategy_candidate,
    list_strategy_candidates,
    record_research_run,
    get_research_run,
    compare_strategy_candidate,
    get_research_comparison_history,
)

from app.services.backtest import (
    execute_historical_backtest,
    get_backtest_history,
    get_backtest_details,
)

from app.services.research_backtest import (
    run_research_backtest,
    get_research_backtest_run,
    get_research_backtest_history,
)

from app.services.research_comparison import (
    compare_research_backtests,
    get_research_comparison_history,
)

from app.services.backtest_validation import (
    validate_backtest_run,
    get_backtest_validation_history,
)
from app.services.historical_replay import (
    get_historical_replay_manifest,
    get_historical_replay_step,
    evaluate_historical_partitions,
)
from app.services.dataset_versions import list_dataset_versions, get_dataset_version
from app.services.research_audit import list_research_audit_events, verify_research_audit_chain
from app.services.research_experiments import (
    persist_research_experiment,
    list_research_experiments,
    get_research_experiment,
)
from app.services.research_regime_comparison import (
    compare_regime_conditioned_experiments,
)
from app.services.research_regime_transitions import attach_regime_transitions

from app.services.research_experiment_comparison import (
    compare_research_experiments,
    list_research_experiment_comparisons,
)
from app.services.research_evidence_governance import (
    classify_research_experiment,
    get_research_evidence_governance,
)

router = APIRouter()


# --------------------------------------------------
# GENERAL SYSTEM ROUTES
# --------------------------------------------------

@router.get("/")
def home():
    return {
        "name": settings.APP_NAME,
        "version": settings.VERSION,
        "status": "operational",
        "trading_mode": settings.TRADING_MODE,
    }


@router.get("/health")
def health():
    return get_system_health()


@router.get("/system/info")
def system_info():
    return {
        "application": settings.APP_NAME,
        "version": settings.VERSION,
        "environment": settings.ENVIRONMENT,
        "trading_mode": settings.TRADING_MODE,
        "execution_enabled": False,
    }


# --------------------------------------------------
# DATABASE ROUTES
# --------------------------------------------------

@router.get("/database/health")
def database_health():
    return get_database_health()


@router.get("/database/summary")
def database_summary():
    return get_database_summary()


# --------------------------------------------------
# MARKET DATA ROUTES
# --------------------------------------------------

@router.post("/market-data/import")
async def import_market_data(
    symbol: str = Query(...),
    timeframe: str = Query(...),
    source: str = Query(...),
    file: UploadFile = File(...),
):
    if file.filename is None or not file.filename.lower().endswith(".csv"):
        raise HTTPException(
            status_code=400,
            detail="Only CSV files are accepted",
        )

    symbol = symbol.upper()
    timeframe = timeframe.upper()

    if symbol not in {"EURUSD", "XAUUSD"}:
        raise HTTPException(
            status_code=400,
            detail="Unsupported instrument",
        )

    allowed_timeframes = {
        "M1", "M5", "M15", "M30",
        "H1", "H4", "D1", "W1",
    }

    if timeframe not in allowed_timeframes:
        raise HTTPException(
            status_code=400,
            detail="Unsupported timeframe",
        )

    if not source.strip() or len(source) > 100:
        raise HTTPException(
            status_code=400,
            detail="Invalid data source",
        )

    content = await file.read(10 * 1024 * 1024 + 1)

    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(
            status_code=413,
            detail="CSV file exceeds 10 MB limit",
        )

    try:
        return import_market_csv(
            content=content,
            symbol=symbol,
            timeframe=timeframe,
            source=source,
        )

    except (ValueError, UnicodeDecodeError) as error:
        raise HTTPException(
            status_code=400,
            detail=str(error),
        )


@router.get("/market-data/summary")
def market_data_summary():
    return get_market_data_summary()


@router.get("/market-data/{symbol}/{timeframe}")
def market_data_history(
    symbol: str,
    timeframe: str,
    limit: int = 500,
):
    symbol = symbol.upper()
    timeframe = timeframe.upper()

    if symbol not in {"EURUSD", "XAUUSD"}:
        raise HTTPException(
            status_code=400,
            detail="Unsupported instrument",
        )

    if limit < 1 or limit > 5000:
        raise HTTPException(
            status_code=400,
            detail="Limit must be between 1 and 5000",
        )

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "candles": get_market_data(
            symbol,
            timeframe,
            limit,
        ),
    }


# --------------------------------------------------
# MARKET INTELLIGENCE ROUTES
# --------------------------------------------------

@router.get("/intelligence/{symbol}/{timeframe}")
def market_intelligence(
    symbol: str,
    timeframe: str,
    limit: int = 500,
    source: str | None = None,
):
    symbol = symbol.upper()
    timeframe = timeframe.upper()

    if symbol not in {"EURUSD", "XAUUSD"}:
        raise HTTPException(
            status_code=400,
            detail="Unsupported instrument",
        )

    allowed_timeframes = {
        "M1", "M5", "M15", "M30",
        "H1", "H4", "D1", "W1",
    }

    if timeframe not in allowed_timeframes:
        raise HTTPException(
            status_code=400,
            detail="Unsupported timeframe",
        )

    if limit < 100 or limit > 5000:
        raise HTTPException(
            status_code=400,
            detail="Limit must be between 100 and 5000",
        )

    try:
        return run_market_analysis(
            symbol=symbol,
            timeframe=timeframe,
            limit=limit,
            source=source,
        )

    except ValueError as error:
        raise HTTPException(
            status_code=409,
            detail=str(error),
        )


@router.get("/intelligence/{symbol}")
def multi_timeframe_intelligence(
    symbol: str,
    timeframes: str = "M15,H1,H4",
    source: str | None = None,
):
    symbol = symbol.upper()

    if symbol not in {"EURUSD", "XAUUSD"}:
        raise HTTPException(
            status_code=400,
            detail="Unsupported instrument",
        )

    allowed = {
        "M1", "M5", "M15", "M30",
        "H1", "H4", "D1", "W1",
    }

    requested = [
        item.strip().upper()
        for item in timeframes.split(",")
        if item.strip()
    ]

    if not requested or len(requested) > 5:
        raise HTTPException(
            status_code=400,
            detail="Request between 1 and 5 timeframes",
        )

    if len(set(requested)) != len(requested):
        raise HTTPException(
            status_code=400,
            detail="Duplicate timeframes are not allowed",
        )

    if not set(requested).issubset(allowed):
        raise HTTPException(
            status_code=400,
            detail="One or more timeframes are unsupported",
        )

    results = {}

    for timeframe in requested:
        try:
            results[timeframe] = run_market_analysis(
                symbol=symbol,
                timeframe=timeframe,
                limit=500,
                source=source,
            )

        except ValueError as error:
            raise HTTPException(
                status_code=409,
                detail=str(error),
            )

    return {
        "symbol": symbol,
        "source": source,
        "analysis": results,
    }


# --------------------------------------------------
# STRATEGY ROUTE
# --------------------------------------------------

@router.get("/strategy/{symbol}/{timeframe}")
def strategy_analysis(
    symbol: str,
    timeframe: str,
    limit: int = 500,
    source: str | None = None,
):
    symbol = symbol.upper()
    timeframe = timeframe.upper()

    supported_symbols = {"EURUSD", "XAUUSD"}

    supported_timeframes = {
        "M1", "M5", "M15", "M30",
        "H1", "H4", "D1", "W1",
    }

    if symbol not in supported_symbols:
        raise HTTPException(
            status_code=400,
            detail="Unsupported symbol.",
        )

    if timeframe not in supported_timeframes:
        raise HTTPException(
            status_code=400,
            detail="Unsupported timeframe.",
        )

    if not 100 <= limit <= 5000:
        raise HTTPException(
            status_code=400,
            detail="Limit must be between 100 and 5000.",
        )

    try:
        return get_strategy_analysis(
            symbol=symbol,
            timeframe=timeframe,
            limit=limit,
            source=source,
        )

    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error),
        )

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Strategy analysis failed.",
        )


# --------------------------------------------------
# RISK ASSESSMENT ROUTES
# --------------------------------------------------

@router.get("/risk/{symbol}/{timeframe}")
def risk_analysis(
    symbol: str,
    timeframe: str,
    limit: int = 500,
    source: str | None = None,
    daily_loss_r: float | None = None,
    drawdown_percent: float | None = None,
    open_risk_r: float | None = None,
):
    symbol = symbol.upper()
    timeframe = timeframe.upper()

    supported_symbols = {"EURUSD", "XAUUSD"}

    supported_timeframes = {
        "M1", "M5", "M15", "M30",
        "H1", "H4", "D1", "W1",
    }

    if symbol not in supported_symbols:
        raise HTTPException(
            status_code=400,
            detail="Unsupported symbol.",
        )

    if timeframe not in supported_timeframes:
        raise HTTPException(
            status_code=400,
            detail="Unsupported timeframe.",
        )

    if not 100 <= limit <= 5000:
        raise HTTPException(
            status_code=400,
            detail="Limit must be between 100 and 5000.",
        )

    try:
        result = get_risk_analysis(
            symbol=symbol,
            timeframe=timeframe,
            limit=limit,
            source=source,
            daily_loss_r=daily_loss_r,
            drawdown_percent=drawdown_percent,
            open_risk_r=open_risk_r,
        )

        record_risk_assessment(
            symbol=symbol,
            timeframe=timeframe,
            assessment=result["risk_assessment"],
        )

        return result

    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error),
        )

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Risk assessment failed.",
        )


@router.get("/risk/history")
def risk_history(limit: int = 50):
    if not 1 <= limit <= 500:
        raise HTTPException(
            status_code=400,
            detail="Limit must be between 1 and 500.",
        )

    assessments = get_risk_assessment_history(limit)

    return {
        "status": "success",
        "count": len(assessments),
        "assessments": assessments,
    }

# --------------------------------------------------
# HISTORICAL PAPER EXECUTION ROUTES
# --------------------------------------------------

@router.post("/paper-execution/simulate")
def paper_execution_simulate(
    payload: dict = Body(...),
):
    required = (
        "symbol",
        "timeframe",
        "side",
        "quantity",
        "daily_loss_r",
        "drawdown_percent",
        "open_risk_r",
    )

    missing = [
        field for field in required
        if field not in payload
    ]

    if missing:
        raise HTTPException(
            status_code=400,
            detail={
                "message": "Missing required fields.",
                "fields": missing,
            },
        )

    order = {
        "symbol": payload["symbol"],
        "timeframe": payload["timeframe"],
        "side": payload["side"],
        "quantity": payload["quantity"],
        "order_type": payload.get("order_type", "market"),
        "source": payload.get("source"),
        "stop_loss": payload.get("stop_loss"),
        "take_profit": payload.get("take_profit"),
    }

    try:
        return simulate_historical_order(
            order=order,
            daily_loss_r=payload["daily_loss_r"],
            drawdown_percent=payload["drawdown_percent"],
            open_risk_r=payload["open_risk_r"],
            limit=payload.get("limit", 5000),
            spread=payload.get("spread"),
            slippage=payload.get("slippage"),
        )

    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error),
        )

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Historical paper simulation failed.",
        )


@router.get("/paper-execution/orders")
def paper_execution_orders(
    limit: int = 100,
):
    if not 1 <= limit <= 500:
        raise HTTPException(
            status_code=400,
            detail="Limit must be between 1 and 500.",
        )

    return {
        "status": "success",
        "orders": get_execution_orders(limit),
    }


@router.get("/paper-execution/positions")
def paper_execution_positions(
    status: str | None = None,
    limit: int = 100,
):
    if not 1 <= limit <= 500:
        raise HTTPException(
            status_code=400,
            detail="Limit must be between 1 and 500.",
        )

    if status not in {None, "open", "closed"}:
        raise HTTPException(
            status_code=400,
            detail="Status must be open or closed.",
        )

    return {
        "status": "success",
        "positions": get_execution_positions(
            status=status,
            limit=limit,
        ),
    }


@router.get("/paper-execution/trades")
def paper_execution_trades(
    limit: int = 100,
):
    if not 1 <= limit <= 500:
        raise HTTPException(
            status_code=400,
            detail="Limit must be between 1 and 500.",
        )

    return {
        "status": "success",
        "trades": get_execution_trades(limit),
    }


@router.get("/paper-execution/performance")
def paper_execution_performance(
    limit: int = 500,
):
    if not 1 <= limit <= 500:
        raise HTTPException(
            status_code=400,
            detail="Limit must be between 1 and 500.",
        )

    return get_execution_performance(limit)

@router.post("/paper-execution/positions/advance")
def advance_paper_positions(
    limit: int = Query(default=100, ge=1, le=500),
    candle_limit: int = Query(default=5000, ge=2, le=20000),
):
    try:
        advancement = advance_open_positions(
            limit=limit,
            candle_limit=candle_limit,
        )

        learning = record_unobserved_trades(limit=500)
        demo_learning = record_unobserved_demo_positions(limit=500)

        return {
            "status": "completed",
            "advancement": advancement,
            "learning": learning,
            "demo_learning": demo_learning,
        }

    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Historical position advancement failed: {exc}",
        )


@router.post("/paper-execution/learning/sync")
def sync_paper_learning(limit: int = Query(default=500, ge=1, le=2000)):
    try:
        execution_learning = record_unobserved_trades(limit=limit)
        demo_learning = record_unobserved_demo_positions(limit=limit)
        return {
            "status": "completed",
            "execution_learning": execution_learning,
            "demo_learning": demo_learning,
            "total_recorded": (
                execution_learning["recorded"] + demo_learning["recorded"]
            ),
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/paper-execution/learning")
def paper_learning_summary(
    limit: int = Query(default=1000, ge=1, le=10000),
):
    try:
        return get_learning_summary(limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

@router.post("/intelligence/feedback/analyse")
def analyse_strategy_feedback(
    limit: int = Query(default=5000, ge=1, le=20000),
    minimum_sample_size: int = Query(
        default=20,
        ge=2,
        le=1000,
    ),
):
    try:
        return generate_strategy_feedback(
            limit=limit,
            minimum_sample_size=minimum_sample_size,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

@router.get("/intelligence/feedback/history")
def strategy_feedback_history(
    limit: int = Query(default=20, ge=1, le=200),
):
    try:
        return get_feedback_history(limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/intelligence/feedback/{report_id}")
def strategy_feedback_detail(report_id: int):
    try:
        return get_feedback_report(report_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

@router.post("/intelligence/validation/walk-forward")
def validate_strategy_walk_forward(
    limit: int = Query(default=10000, ge=1, le=20000),
    development_ratio: float = Query(
        default=0.70,
        ge=0.50,
        le=0.90,
    ),
    minimum_observations: int = Query(
        default=20,
        ge=4,
        le=1000,
    ),
    window_count: int = Query(default=3, ge=2, le=10),
):
    try:
        return run_walk_forward_validation(
            limit=limit,
            development_ratio=development_ratio,
            minimum_observations=minimum_observations,
            window_count=window_count,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/intelligence/validation/walk-forward/history")
def walk_forward_history(
    limit: int = Query(default=20, ge=1, le=200),
):
    try:
        return get_walk_forward_history(limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/intelligence/validation/walk-forward/{report_id}")
def walk_forward_report_detail(report_id: int):
    try:
        return get_walk_forward_report(report_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

@router.post("/research/candidates")
def create_research_candidate(payload: dict = Body(...)):
    try:
        return create_strategy_candidate(
            name=payload.get("name", ""),
            description=payload.get("description", ""),
            base_version=payload.get("base_version", ""),
            symbol=payload.get("symbol", ""),
            timeframe=payload.get("timeframe", ""),
            parameters=payload.get("parameters", {}),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/research/candidates")
def research_candidates(
    limit: int = Query(default=100, ge=1, le=500),
):
    return list_strategy_candidates(limit=limit)


@router.get("/research/candidates/{candidate_id}")
def research_candidate_detail(candidate_id: int):
    try:
        return get_strategy_candidate(candidate_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/research/runs")
def create_research_run(payload: dict = Body(...)):
    try:
        return record_research_run(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/research/runs/{run_id}")
def research_run_detail(run_id: int):
    try:
        return get_research_run(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/research/compare")
def compare_research_runs(payload: dict = Body(...)):
    try:
        return compare_strategy_candidate(
            candidate_id=int(payload["candidate_id"]),
            baseline_run_id=int(payload["baseline_run_id"]),
            candidate_run_id=int(payload["candidate_run_id"]),
            minimum_observations=int(
                payload.get("minimum_observations", 30)
            ),
            minimum_improvement_percent=float(
                payload.get("minimum_improvement_percent", 5.0)
            ),
        )
    except KeyError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Missing field: {exc.args[0]}",
        )
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/research/comparisons")
def research_comparison_history(
    candidate_id: int | None = None,
    limit: int = Query(default=100, ge=1, le=500),
):
    return get_research_comparison_history(
        candidate_id=candidate_id,
        limit=limit,
    )


# --------------------------------------------------
# HISTORICAL DATA REPLAY (RESEARCH ONLY)
# --------------------------------------------------

@router.get("/research/replay/manifest")
def historical_replay_manifest_endpoint(
    symbol: str = Query(...),
    timeframe: str = Query(...),
    source: str | None = Query(default=None),
    limit: int = Query(default=5000, ge=101, le=10000),
    training_fraction: float = Query(default=0.60, ge=0.50, le=0.80),
    validation_fraction: float = Query(default=0.20, ge=0.10, le=0.30),
    warmup_candles: int = Query(default=50, ge=1, le=500),
):
    try:
        return get_historical_replay_manifest(
            symbol, timeframe, source, limit,
            training_fraction, validation_fraction, warmup_candles,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@router.get("/research/replay/step")
def historical_replay_step_endpoint(
    symbol: str = Query(...),
    timeframe: str = Query(...),
    source: str = Query(...),
    partition: str = Query(...),
    cursor: int = Query(..., ge=0),
    limit: int = Query(default=5000, ge=101, le=10000),
    lookback: int = Query(default=100, ge=1, le=500),
):
    try:
        return get_historical_replay_step(
            symbol, timeframe, source, partition, cursor, limit, lookback,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))




@router.post("/research/replay/evaluate")
def historical_replay_evaluate_endpoint(
    symbol: str = Query(...),
    timeframe: str = Query(...),
    source: str = Query(...),
    limit: int = Query(default=5000, ge=101, le=10000),
    parameters: dict | None = Body(default=None),
):
    try:
        report = evaluate_historical_partitions(
            symbol=symbol,
            timeframe=timeframe,
            source=source,
            limit=limit,
            parameters=parameters,
        )
        report = attach_regime_transitions(report, symbol, timeframe, source, limit)
        return persist_research_experiment(report)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))




# IMMUTABLE HISTORICAL DATASET VERSIONS
# --------------------------------------------------

@router.get("/research/datasets/versions")
def dataset_version_history_endpoint(
    symbol: str | None = None,
    timeframe: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
):
    try:
        return list_dataset_versions(symbol=symbol, timeframe=timeframe, limit=limit)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@router.get("/research/datasets/versions/{dataset_version_id}")
def dataset_version_detail_endpoint(dataset_version_id: str):
    result = get_dataset_version(dataset_version_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Dataset version not found.")
    return result


# REPRODUCIBLE RESEARCH EXPERIMENT REGISTRY
# --------------------------------------------------

@router.get("/research/experiments")
def research_experiment_history_endpoint(
    symbol: str | None = None,
    timeframe: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
):
    try:
        return list_research_experiments(
            symbol=symbol, timeframe=timeframe, limit=limit
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@router.get("/research/experiments/{experiment_id}")
def research_experiment_detail_endpoint(experiment_id: str):
    result = get_research_experiment(experiment_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Research experiment not found.")
    return result


@router.post("/research/experiments/compare-regimes")
def compare_regime_conditioned_experiments_endpoint(payload: dict = Body(...)):
    try:
        return compare_regime_conditioned_experiments(
            baseline_experiment_id=str(payload.get("baseline_experiment_id", "")),
            candidate_experiment_id=str(payload.get("candidate_experiment_id", "")),
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@router.post("/research/experiments/compare")
def compare_research_experiments_endpoint(payload: dict = Body(...)):
    try:
        return compare_research_experiments(
            baseline_experiment_id=str(payload.get("baseline_experiment_id", "")),
            candidate_experiment_id=str(payload.get("candidate_experiment_id", "")),
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@router.get("/research/experiment-comparisons")
def research_experiment_comparison_history_endpoint(
    limit: int = Query(default=50, ge=1, le=200),
):
    try:
        return list_research_experiment_comparisons(limit=limit)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@router.post("/research/experiments/{experiment_id}/governance")
def classify_research_experiment_endpoint(experiment_id: str, payload: dict = Body(...)):
    try:
        return classify_research_experiment(
            experiment_id=experiment_id,
            evidence_classification=payload.get("evidence_classification", ""),
            parent_experiment_id=payload.get("parent_experiment_id") or None,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@router.get("/research/evidence-governance")
def research_evidence_governance_history_endpoint(
    experiment_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=200),
):
    try:
        return get_research_evidence_governance(experiment_id=experiment_id, limit=limit)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))

# HISTORICAL BACKTEST ROUTES
# --------------------------------------------------

@router.post("/research/backtests/run")
def run_backtest_endpoint(
    symbol: str = Query(...),
    timeframe: str = Query(...),
    source: str | None = Query(default=None),
    limit: int = Query(default=5000, ge=101, le=10000),
    parameters: dict | None = Body(default=None),
):
    try:
        return execute_historical_backtest(
            symbol=symbol,
            timeframe=timeframe,
            source=source,
            limit=limit,
            parameters=parameters,
        )

    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error),
        )

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Historical backtest failed.",
        )


@router.get("/research/backtests/history")
def backtest_history_endpoint(
    limit: int = Query(default=50, ge=1, le=200),
):
    backtests = get_backtest_history(limit)
    return {
        "status": "success",
        "count": len(backtests),
        "backtests": backtests,
    }


@router.get("/research/backtests/{backtest_id}")
def backtest_details_endpoint(backtest_id: str):
    result = get_backtest_details(backtest_id)

    if result is None:
        raise HTTPException(
            status_code=404,
            detail="Backtest run not found.",
        )

    return result


# --------------------------------------------------
# RESEARCH-BACKTEST INTEGRATION
# --------------------------------------------------

@router.post("/research/backtests/research-run")
def research_backtest_endpoint(
    symbol: str = Query(...),
    timeframe: str = Query(...),
    run_type: str = Query(...),
    source: str | None = Query(default=None),
    candidate_id: str | None = Query(default=None),
    limit: int = Query(default=5000, ge=101, le=10000),
):
    try:
        return run_research_backtest(
            symbol=symbol,
            timeframe=timeframe,
            source=source,
            run_type=run_type,
            candidate_id=candidate_id,
            limit=limit,
        )

    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error),
        )

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Research backtest failed.",
        )


@router.get("/research/backtests/research-runs")
def research_backtest_history_endpoint(
    limit: int = Query(default=50, ge=1, le=200),
):
    runs = get_research_backtest_history(limit)

    return {
        "status": "success",
        "count": len(runs),
        "runs": runs,
    }


@router.get("/research/backtests/research-runs/{research_run_id}")
def research_backtest_detail_endpoint(research_run_id: str):
    result = get_research_backtest_run(research_run_id)

    if result is None:
        raise HTTPException(
            status_code=404,
            detail="Research backtest run not found.",
        )

    return result


# --------------------------------------------------
# RESEARCH BACKTEST COMPARISON
# --------------------------------------------------

@router.post("/research/backtests/compare")
def compare_research_backtests_endpoint(
    candidate_id: str = Query(...),
    baseline_run_id: str = Query(...),
    candidate_run_id: str = Query(...),
    minimum_observations: int = Query(default=30, ge=1),
    minimum_improvement_percent: float = Query(default=5.0, ge=0),
):
    try:
        return compare_research_backtests(
            candidate_id=candidate_id,
            baseline_run_id=baseline_run_id,
            candidate_run_id=candidate_run_id,
            minimum_observations=minimum_observations,
            minimum_improvement_percent=minimum_improvement_percent,
        )

    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error),
        )

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Research comparison failed.",
        )


@router.get("/research/backtests/comparisons")
def research_comparison_history_endpoint(
    candidate_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
):
    results = get_research_comparison_history(
        candidate_id=candidate_id,
        limit=limit,
    )

    return {
        "status": "success",
        "count": len(results),
        "comparisons": results,
    }

# --------------------------------------------------
# BACKTEST VALIDATION
# --------------------------------------------------

@router.post("/research/backtests/{backtest_id}/validate")
def validate_backtest_endpoint(
    backtest_id: str,
    development_fraction: float = Query(
        default=0.70,
        ge=0.50,
        le=0.90,
    ),
    minimum_validation_trades: int = Query(
        default=20,
        ge=1,
    ),
):
    try:
        return validate_backtest_run(
            backtest_id=backtest_id,
            development_fraction=development_fraction,
            minimum_validation_trades=minimum_validation_trades,
        )

    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error),
        )

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Backtest validation failed.",
        )


@router.get("/research/backtests/validation/history")
def backtest_validation_history_endpoint(
    backtest_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
):
    reports = get_backtest_validation_history(
        backtest_id=backtest_id,
        limit=limit,
    )

    return {
        "status": "success",
        "count": len(reports),
        "reports": reports,
    }



@router.get("/research/experiments/{experiment_id}/audit")
def research_experiment_audit_endpoint(
    experiment_id: str,
    limit: int = Query(default=100, ge=1, le=500),
):
    try:
        if not get_research_experiment(experiment_id):
            raise HTTPException(status_code=404, detail="Research experiment not found.")
        return {
            **list_research_audit_events("research_experiment", experiment_id, limit),
            "chain": verify_research_audit_chain(),
        }
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        raise HTTPException(status_code=409, detail="Research audit integrity verification failed.")

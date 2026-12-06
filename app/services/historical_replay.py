from app.intelligence.data_access import load_candles
from app.intelligence.historical_replay import build_replay_manifest, build_replay_step


def _load(symbol: str, timeframe: str, source: str | None, limit: int):
    symbol = str(symbol).upper().strip()
    timeframe = str(timeframe).upper().strip()
    limit = int(limit)
    if not 101 <= limit <= 10000:
        raise ValueError("limit must be between 101 and 10000.")
    dataset = load_candles(symbol=symbol, timeframe=timeframe, limit=limit, source=source)
    candles = dataset["candles"]
    resolved_source = dataset["source"]
    if not candles:
        raise ValueError("No historical candles are available for replay.")
    if not resolved_source:
        raise ValueError("A single historical data source must be selected.")
    return symbol, timeframe, resolved_source, candles


def get_historical_replay_manifest(
    symbol: str, timeframe: str, source: str | None = None, limit: int = 5000,
    training_fraction: float = 0.60, validation_fraction: float = 0.20,
    warmup_candles: int = 50,
) -> dict:
    symbol, timeframe, resolved_source, candles = _load(symbol, timeframe, source, limit)
    return build_replay_manifest(
        candles, symbol, timeframe, resolved_source,
        training_fraction=training_fraction,
        validation_fraction=validation_fraction,
        warmup_candles=warmup_candles,
    )


def get_historical_replay_step(
    symbol: str, timeframe: str, source: str, partition: str, cursor: int,
    limit: int = 5000, lookback: int = 100,
) -> dict:
    symbol, timeframe, resolved_source, candles = _load(symbol, timeframe, source, limit)
    manifest = build_replay_manifest(candles, symbol, timeframe, resolved_source)
    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "source": resolved_source,
        "dataset_fingerprint": manifest["dataset_fingerprint"],
        **build_replay_step(candles, manifest, partition, cursor, lookback),
    }


def evaluate_historical_partitions(
    symbol: str,
    timeframe: str,
    source: str | None = None,
    limit: int = 5000,
    parameters: dict | None = None,
    spread: float | None = None,
    slippage: float | None = None,
) -> dict:
    """Evaluate one frozen strategy across chronological, isolated data partitions."""
    from app.intelligence.backtest import (
        run_historical_backtest,
        validate_backtest_parameters,
    )
    from app.intelligence.research_strategy import RESEARCH_STRATEGY_VERSION
    from app.intelligence.historical_replay import build_replay_manifest
    from app.services.research_regime_attribution import attribute_trade_regimes
    from app.intelligence.research_statistics import (
        assess_research_statistics,
        assess_chronological_stability,
    )

    symbol = str(symbol).upper().strip()
    timeframe = str(timeframe).upper().strip()
    symbol, timeframe, resolved_source, candles = _load(
        symbol, timeframe, source, limit
    )
    config = validate_backtest_parameters(parameters)
    manifest = build_replay_manifest(
        candles, symbol, timeframe, resolved_source,
        warmup_candles=max(50, config["minimum_candles"]),
    )
    partitions = {}
    for name, section in manifest["split"]["partitions"].items():
        start = section["start_index"]
        end = section["end_index_exclusive"]
        partition_rows = candles[:end]
        scored_count = end - start
        if len(partition_rows) < config["minimum_candles"] + 1 or scored_count < 2:
            partitions[name] = {
                "status": "insufficient_data",
                "scored_candles": scored_count,
                "required_candles": config["minimum_candles"] + 1,
                "metrics": None,
                "trades": [],
            }
            continue
        result = run_historical_backtest(
            candles=partition_rows,
            symbol=symbol,
            timeframe=timeframe,
            source=resolved_source,
            parameters=config,
            spread=spread,
            slippage=slippage,
            evaluation_start_index=start,
        )
        trades = result["trades"]
        regime_attribution = attribute_trade_regimes(candles, trades)
        partitions[name] = {
            "status": "completed",
            "period_start": section["period_start"],
            "period_end": section["period_end"],
            "scored_candles": scored_count,
            "warmup_candles": section["warmup_candles"],
            "metrics": result["metrics"],
            "trade_count": len(trades),
            "regime_attribution": regime_attribution,
            "statistical_assessment": assess_research_statistics(
                [trade["net_pnl"] for trade in trades]
            ),
            "chronological_stability": assess_chronological_stability(
                [trade["net_pnl"] for trade in sorted(
                    trades, key=lambda item: str(item.get("exit_timestamp", ""))
                )]
            ),
            "forced_end_exits": sum(
                trade["exit_reason"] == "end_of_dataset" for trade in trades
            ),
            "trades": trades,
        }

    return {
        "status": "completed" if all(
            item["status"] == "completed" for item in partitions.values()
        ) else "partial",
        "evaluation_engine_version": "1.2.0",
        "backtest_engine_version": result["engine_version"] if "result" in locals() else "1.0.0",
        "strategy": "KITT Parameterized Research Strategy",
        "strategy_version": RESEARCH_STRATEGY_VERSION,
        "symbol": symbol,
        "timeframe": timeframe,
        "source": resolved_source,
        "dataset_fingerprint": manifest["dataset_fingerprint"],
        "dataset": manifest["dataset"],
        "split": manifest["split"],
        "partitions": partitions,
        "controls": {
            "chronological_split": True,
            "indicator_warmup_uses_prior_history_only": True,
            "signals_scored_only_inside_own_partition": True,
            "positions_closed_within_own_partition": True,
            "test_partition_used_for_parameter_tuning": False,
            "parameter_optimization_performed": False,
            "future_candles_exposed_to_signal_engine": False,
            "execution_enabled": False,
        },
        "parameters": config,
        "cost_assumptions": {
            "spread": spread,
            "slippage": slippage,
            "defaults_used_when_null": True,
        },
        "disclaimer": (
            "Historical simulated research only. Results depend on data quality, "
            "cost assumptions and model limitations; they do not predict or guarantee "
            "future outcomes. The test partition is a final holdout and must not be "
            "used to tune strategy parameters."
        ),
    }

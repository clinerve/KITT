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
        "dataset_provenance": manifest["provenance"],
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
        DEFAULT_COSTS,
        run_historical_backtest,
        validate_backtest_parameters,
    )
    from app.intelligence.research_strategy import RESEARCH_STRATEGY_VERSION
    from app.intelligence.historical_replay import build_replay_manifest
    from app.services.dataset_versions import persist_dataset_version
    from app.services.research_regime_attribution import attribute_trade_regimes
    from app.services.research_regime_robustness import assess_regime_robustness
    from app.services.data_quality import inspect_candles
    from app.services.research_evidence_quality import assess_research_evidence_quality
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
    dataset_version = persist_dataset_version(
        candles, symbol, timeframe, resolved_source, manifest["provenance"]
    )
    # Historical integrity is assessed independently of live-feed staleness.
    # Historical integrity is assessed independently of live-feed staleness.
    dataset_quality = inspect_candles(candles, timeframe, stale_after_seconds=10**15)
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

        # Re-run the same frozen signals and partition with progressively
        # higher transaction-cost assumptions. This is descriptive stress
        # testing, not parameter optimisation or execution.
        base_spread = (
            float(DEFAULT_COSTS[symbol]["spread"])
            if spread is None else float(spread)
        )
        base_slippage = (
            float(DEFAULT_COSTS[symbol]["slippage"])
            if slippage is None else float(slippage)
        )
        stress_scenarios = []
        baseline_signals = [
            trade["signal_timestamp"] for trade in trades
        ]
        for multiplier in (1.0, 1.25, 1.5, 2.0):
            if multiplier == 1.0:
                scenario_result = result
                label = "baseline"
            else:
                scenario_result = run_historical_backtest(
                    candles=partition_rows,
                    symbol=symbol,
                    timeframe=timeframe,
                    source=resolved_source,
                    parameters=config,
                    spread=base_spread * multiplier,
                    slippage=base_slippage * multiplier,
                    evaluation_start_index=start,
                )
                label = f"{multiplier:.2f}x_cost"
                scenario_signals = [
                    trade["signal_timestamp"]
                    for trade in scenario_result["trades"]
                ]
                if scenario_signals != baseline_signals:
                    raise RuntimeError(
                        "Cost stress scenarios changed the underlying signal sequence."
                    )
            metrics = scenario_result["metrics"]
            stress_scenarios.append({
                "name": label,
                "cost_multiplier": multiplier,
                "spread": round(base_spread * multiplier, 10),
                "slippage": round(base_slippage * multiplier, 10),
                "trade_count": metrics["trade_count"],
                "win_rate": metrics["win_rate"],
                "net_pnl": metrics["net_pnl"],
                "total_costs": metrics["total_costs"],
                "profit_factor": metrics["profit_factor"],
                "max_drawdown": metrics["max_drawdown"],
            })

        baseline_net = float(result["metrics"]["net_pnl"])
        stressed_nets = [
            float(item["net_pnl"]) for item in stress_scenarios
        ]
        if len(trades) < 5:
            sensitivity = "insufficient_sample"
        elif baseline_net < 0:
            sensitivity = "negative_at_baseline"
        elif any(value < 0 for value in stressed_nets[1:]):
            sensitivity = "turns_negative_under_stress"
        else:
            sensitivity = "non_negative_through_maximum_stress"

        for scenario in stress_scenarios:
            scenario["net_pnl_delta_vs_baseline"] = round(
                float(scenario["net_pnl"]) - baseline_net, 10
            )

        robustness_assessment = {
            "version": "1.0.0",
            "status": "completed",
            "sensitivity": sensitivity,
            "sample_warning": (
                "Fewer than five trades; cost sensitivity is highly uncertain."
                if len(trades) < 5 else None
            ),
            "signals_held_constant": True,
            "scenarios": stress_scenarios,
            "interpretation": (
                "Historical sensitivity to explicit transaction-cost multipliers. "
                "This does not establish future execution costs or future performance."
            ),
        }

        from app.services.research_structure_transitions import analyse_structure_transitions

        structure_transitions = analyse_structure_transitions(candles, start, end, swing_window=3)
        from app.services.research_structural_breaks import analyse_structural_breaks

        structural_breaks = analyse_structural_breaks(candles, start, end, swing_window=3)
        from app.services.research_breakout_outcomes import analyse_breakout_outcomes

        breakout_outcomes = analyse_breakout_outcomes(
            candles, structural_breaks, start, end, horizon_bars=5
        )
        from app.services.research_liquidity_sweeps import analyse_liquidity_sweeps

        liquidity_sweeps = analyse_liquidity_sweeps(
            candles, start, end, swing_window=3
        )
        from app.services.research_liquidity_sweep_outcomes import analyse_liquidity_sweep_outcomes

        liquidity_sweep_outcomes = analyse_liquidity_sweep_outcomes(
            candles, liquidity_sweeps, start, end, horizon_bars=5
        )
        from app.services.research_event_confluence import analyse_event_confluence

        event_confluence = analyse_event_confluence(
            structural_breaks, liquidity_sweeps, liquidity_sweep_outcomes, start, end
        )
        from app.services.research_event_sequences import analyse_event_sequences

        event_sequences = analyse_event_sequences(
            candles, structural_breaks, liquidity_sweeps,
            liquidity_sweep_outcomes, start, end
        )
        regime_attribution = attribute_trade_regimes(candles, trades)
        regime_robustness = assess_regime_robustness(regime_attribution)
        statistical_assessment = assess_research_statistics(
            [trade["net_pnl"] for trade in trades]
        )
        chronological_stability = assess_chronological_stability(
            [trade["net_pnl"] for trade in sorted(
                trades, key=lambda item: str(item.get("exit_timestamp", ""))
            )]
        )
        evidence_quality = assess_research_evidence_quality(
            dataset_quality,
            len(trades),
            statistical_assessment,
            chronological_stability,
            regime_robustness,
            {
                "signals_scored_only_inside_own_partition": True,
                "positions_closed_within_own_partition": True,
                "test_partition_used_for_parameter_tuning": False,
                "parameter_optimization_performed": False,
            },
        )
        partitions[name] = {
            "status": "completed",
            "period_start": section["period_start"],
            "period_end": section["period_end"],
            "scored_candles": scored_count,
            "warmup_candles": section["warmup_candles"],
            "metrics": result["metrics"],
            "trade_count": len(trades),
            "robustness_assessment": robustness_assessment,
            "regime_attribution": regime_attribution,
            "regime_robustness": regime_robustness,
            "structure_transitions": structure_transitions,
            "structural_breaks": structural_breaks,
            "breakout_outcomes": breakout_outcomes,
            "liquidity_sweeps": liquidity_sweeps,
            "liquidity_sweep_outcomes": liquidity_sweep_outcomes,
            "event_confluence": event_confluence,
            "event_sequences": event_sequences,
            "statistical_assessment": statistical_assessment,
            "chronological_stability": chronological_stability,
            "evidence_quality": evidence_quality,
            "forced_end_exits": sum(
                trade["exit_reason"] == "end_of_dataset" for trade in trades
            ),
            "trades": trades,
        }

    report = {
        "status": "completed" if all(
            item["status"] == "completed" for item in partitions.values()
        ) else "partial",
        "evaluation_engine_version": "2.4.0",
        "backtest_engine_version": result["engine_version"] if "result" in locals() else "1.0.0",
        "strategy": "KITT Parameterized Research Strategy",
        "strategy_version": RESEARCH_STRATEGY_VERSION,
        "symbol": symbol,
        "timeframe": timeframe,
        "source": resolved_source,
        "dataset_fingerprint": manifest["dataset_fingerprint"],
        "dataset_provenance": manifest["provenance"],
        "dataset_version": dataset_version,
        "dataset_quality": dataset_quality,
        "dataset": manifest["dataset"],
        "split": manifest["split"],
        "partitions": partitions,
        "controls": {
            "chronological_split": True,
            "indicator_warmup_uses_prior_history_only": True,
            "signals_scored_only_inside_own_partition": True,
            "structure_transitions_are_partition_isolated": True,
            "structural_breaks_are_partition_isolated": True,
            "breakout_outcomes_are_partition_isolated": True,
            "liquidity_sweeps_are_partition_isolated": True,
            "liquidity_sweep_outcomes_are_partition_isolated": True,
            "event_confluence_is_partition_isolated": True,
            "event_sequences_are_partition_isolated": True,
            "positions_closed_within_own_partition": True,
            "test_partition_used_for_parameter_tuning": False,
            "parameter_optimization_performed": False,
            "stress_scenarios_reuse_identical_signals": True,
            "future_candles_exposed_to_signal_engine": False,
            "execution_enabled": False,
        },
        "parameters": config,
        "cost_assumptions": {
            "spread": (
                float(DEFAULT_COSTS[symbol]["spread"])
                if spread is None else float(spread)
            ),
            "slippage": (
                float(DEFAULT_COSTS[symbol]["slippage"])
                if slippage is None else float(slippage)
            ),
            "defaults_used_when_null": True,
            "stress_method": {
                "version": "1.0.0",
                "cost_multipliers": [1.0, 1.25, 1.5, 2.0],
                "applies_to": ["spread", "slippage"],
                "strategy_parameters_unchanged": True,
            },
        },
        "disclaimer": (
            "Historical simulated research only. Results depend on data quality, "
            "cost assumptions and model limitations; they do not predict or guarantee "
            "future outcomes. The test partition is a final holdout and must not be "
            "used to tune strategy parameters."
        ),
    }
    from app.services.research_dataset_lineage import validate_experiment_dataset_lineage

    report["lineage_verification"] = validate_experiment_dataset_lineage(report)
    report["controls"]["dataset_lineage_verified"] = (
        report["lineage_verification"]["status"] == "verified"
    )
    return report

# KITT Auto Bot Operating Model

## Purpose

KITT's Auto Bot is one continuously running paper-trading research system with three selectable operating sections. The sections share market-data ingestion, data-quality checks, strategy evaluation, portfolio state, risk controls, position monitoring, persistence, and audit logging.

**Operating boundary:** this project remains research and paper simulation only. No live broker credentials, live order routing, or real-money execution are part of this design.

## System layout

1. Market-data service receives candles and records provider health and timestamps.
2. Data-quality gate rejects stale, incomplete, duplicated, or malformed data.
3. Market intelligence evaluates the latest closed candle and relevant timeframes.
4. Section router applies the selected section's strategy rules.
5. Shared risk gate checks account state, open exposure, position count, drawdown, and session limits.
6. Paper execution records simulated entries and exits.
7. Position manager continuously marks open positions and evaluates exit conditions.
8. Session/portfolio manager updates targets, limits, and performance.
9. Activity log records every decision, rejection, simulated fill, exit, pause, and error.

A failed or stale market feed must fail closed: no new simulated entries are created from untrusted data. Existing paper positions remain visible and are marked only when valid prices are available.

## Section 1 — Quick Trading (paper simulation)

Objective: evaluate short-horizon strategy candidates and manage a bounded simulation session.

- Uses configurable short timeframes, with higher-timeframe context as a filter.
- Evaluates only completed candles by default; intrabar evaluation must be explicitly identified as provisional.
- Can simulate more than one open position, subject to shared limits.
- Each simulated position has its own invalidation/stop reference and exit target.
- Tracks session realised P&L separately from unrealised P&L.
- Session target reached: stop creating new entries and enter TARGET_PAUSE; continue monitoring existing positions under their exit rules.
- Session loss limit reached, feed becomes stale, risk gate fails, or operator pauses: stop creating new entries and enter a safe paused state.
- Never increases position size or entry frequency to recover losses.

Suggested state machine: DISABLED -> MONITORING -> ELIGIBLE -> PAPER_OPEN -> MONITORING; session terminal states are TARGET_PAUSE, LOSS_PAUSE, DATA_PAUSE, and MANUAL_PAUSE. A new session requires an explicit reset.

## Section 2 — Position Trading (paper simulation)

Objective: evaluate fewer, more selective directional setups intended to remain open longer.

- Uses a higher-timeframe directional/context check and a lower-timeframe entry confirmation.
- A setup is recorded as PENDING, then becomes ACTIVE only after its defined confirmation is observed.
- Setup records include direction, thesis, entry condition, invalidation level, target/exit policy, source candles, and expiry.
- Setup lifecycle uses the existing setup lifecycle service; invalidated or expired setups cannot be reactivated.
- A paper position is opened only after all required confirmations and the shared risk gate pass.
- Position management continues independently of whether a new setup is found.

## Section 3 — Portfolio Management

This is a supervisory layer, not a third signal generator.

- Aggregates paper positions across Sections 1 and 2.
- Enforces account-wide open-position, symbol concentration, margin, and drawdown limits.
- Detects conflicting or highly concentrated exposure.
- Tracks section-level and combined performance.
- Can pause new entries across all sections when an account-wide guardrail is reached.
- Does not silently change a strategy's parameters.

## Shared controls and invariants

- One paper account and one authoritative position ledger.
- All sections use the same risk gate and position manager.
- Every entry must have a valid stop/invalidation reference before simulation.
- Configured position-count caps are hard limits, not targets.
- Session profit objectives are stop-entry thresholds, not guaranteed returns.
- Profit target reached does not force-close a position unless the configured exit policy says so; it pauses new entries and manages existing positions safely.
- No averaging down, martingale sizing, revenge logic, or automatic risk escalation.
- Idempotency keys prevent duplicate entries when a scheduler retries a cycle.
- A single scheduler/worker lease prevents overlapping cycles.
- Every cycle stores start/end time, feed age, evaluated candle timestamp, decisions, risk results, and errors.
- Startup recovery reconciles persisted sessions and positions before monitoring resumes.
- Default mode is MONITOR_ONLY; autonomous operation is limited to the isolated paper environment.

## Monitoring cadence

Use event-driven updates where the provider supports them. Otherwise poll at a configurable interval aligned to the selected timeframe. Do not run a one-minute strategy against stale hourly data or treat repeated copies of the same candle as new information. Position marking cadence and strategy evaluation cadence are separate settings.

## Hosting and access model

- Source of truth: GitHub repository.
- Development: GitHub Codespaces or a local development environment; neither should be treated as the permanent always-on runtime.
- Runtime: a continuously running cloud application/worker on a suitable hosting service, with persistent storage for SQLite during early paper testing or managed PostgreSQL when multi-worker reliability is needed.
- UI: browser dashboard opened from the hosted application URL on the user's tablet or computer.
- Market data: a configured provider with documented symbols, timeframes, rate limits, timestamps, and licensing.
- Secrets: provider credentials stored as host-managed environment secrets, never committed to Git.
- Reliability: health checks, restart policy, persistent database backups, logs, and an alert channel.

The app is not continuously working merely because the dashboard is open. The backend worker must be deployed, running, connected to valid data, and reporting healthy heartbeats.

## Delivery sequence

1. Inspect and consolidate existing feed monitor, scheduler, orchestrator, setup lifecycle, demo account, risk, and position monitor services.
2. Add a persisted Auto Bot configuration and session state model.
3. Add a single-cycle paper Auto Bot service with idempotency and shared risk checks.
4. Add a non-overlapping background worker and startup recovery.
5. Add section-specific evaluation adapters for Quick Trading and Position Trading.
6. Add portfolio aggregation and global pause controls.
7. Add dashboard controls, session status, decision trace, and performance panels.
8. Test stale-feed handling, duplicate-cycle prevention, target/loss pauses, restart recovery, concurrent worker protection, and risk-limit rejection.

## Current implementation observations

The repository already contains building blocks for orchestration, feed ingestion/monitoring, research scheduling, setup lifecycle, demo accounts, simulated position monitoring, risk assessment, and a MONITOR_ONLY / AUTONOMOUS_DEMO control. These are not yet proof of a complete continuous Auto Bot. The next engineering step is to connect them through one persisted Auto Bot cycle and worker, then expose the three sections in the existing Trading Zone rather than creating separate applications.


## Implementation progress — monitoring foundation

The first integration slice now exists in the repository:

- app/services/auto_bot.py persists Auto Bot configuration, session records, cycle history, and a cross-process SQLite worker lease. Its Portfolio section reads the current virtual demo account metrics and open positions.
- app/api/auto_bot_routes.py exposes configuration, status, session start/stop, one-shot cycle, and cycle-history endpoints.
- app/main.py initializes the schema and starts/stops the background worker with application lifecycle.
- app/static/v2/js/trading-zone.js adds an Auto Bot tab to the existing Trading Zone.
- tests/test_auto_bot.py covers safe defaults, invalid section/mode rejection, session lifecycle, and disabled-cycle behavior.

**Current runtime limitation:** the worker now calls the configured HTTPS market-data provider for each selected symbol, ingests and validates the returned candles, and only runs the research orchestrator when feed quality is healthy. It does not yet create simulated entries, manage session profit/loss objectives, or aggregate exposure across sections. The dashboard states this explicitly. Configuration defaults to disabled and MONITOR_ONLY; no broker orders are possible through this feature.

Before enabling a hosted worker, configure and verify a market-data provider, persistent storage, process supervision, and a single-worker deployment. Run the full test suite and JavaScript syntax checks in the Codespace before deploying.


## Implementation progress — strategy evaluation integration

The Auto Bot monitoring cycle now invokes the repository's existing `get_strategy_analysis` service after a healthy provider ingestion and a completed research-orchestration attempt. The cycle report records the strategy status, strategy name/version, signal classification, indicator timestamp, metrics, and reasons. This is an audit/research result only. The risk gate is not represented as passed, and no paper position or broker order is created. A future paper-execution milestone must first provide complete account/session risk inputs, validate a stop reference and position sizing, enforce idempotency and position caps, and add position lifecycle tests before any simulated entry path is enabled.


## Market-data provider configuration

For local development, copy .env.example to .env and set KITT_MARKET_DATA_URL to the HTTPS endpoint supplied by the selected market-data provider. Add its token to KITT_MARKET_DATA_TOKEN if required, and adjust KITT_MARKET_DATA_CANDLES_PATH or the KITT_FIELD_* mappings to match the provider's documented JSON response. Keep .env out of Git. The Auto Bot will refuse to run research for a symbol when ingestion fails or feed quality is not healthy.

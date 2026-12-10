# KITT completion roadmap

**Branch reviewed:** `batch-11-integration`  
**Baseline commit:** `460053b97b1817d24d0286c028ec7c8473cc5278`  
**Review date:** 2026-12-10  
**Purpose:** track the seven product milestones against repository evidence and prevent further expansion of low-priority infrastructure while the end-to-end product is being validated.

This is an implementation audit, not a claim that the product has passed runtime acceptance. Source files and route registrations were inspected. The full Codespaces test suite and real-provider ingestion were not executable from this repository review.

## Validation and branch baseline — 2026-12-10

- Active integration line: `batch-11-integration`. Keep advancing the existing KITT workspace and runtime on this branch; do not replace it with the smaller parallel `main` implementation.
- Latest completed full GitHub Actions run: commit `48d2c7c73d3bdbbc257a1dc35d4e9f0ec54ca473`; **546 passed**, 4 existing FastAPI lifecycle deprecation warnings. Python compilation, every dashboard JavaScript syntax check and `git diff --check` all passed. Run: https://github.com/clinerve/KITT/actions/runs/48556247510. The workflow job completed successfully.
- The prior `527 passed, 1 failed` report was an intermediate run, not the latest clean baseline. A later clean run reached 528 passed; the current integration fix brings the branch to 529 passed.
- The current verified integration-branch baseline is 546 passing tests on `48d2c7c`; do not mix this count with other branches or earlier runs.
- A separate `main`-branch CI run reported 111 passed. Those 111 are not 111 new tests to add arithmetically: 17 of its 18 test-module paths already exist on this integration branch. Its only test module absent here is `tests/test_auto_bot.py` (8 test functions), which belongs to a parallel Auto Bot implementation. Do not copy that separate worker/service into KITT; extend the existing KITT Autonomous Runtime, scheduler, research workers and Trading Zone instead.
- The existing asynchronous orchestration path now fingerprints each finalized research report with SHA-256, appends a `research_run` event to the shared audit chain, and exposes per-run audit history at `GET /orchestrator-api/runs/{run_id}/audit`. Audit receipt, route, and missing-run behavior are covered by three new tests.
- The Market Monitor now has provider-backed live polling (60-second interval while the workspace is open), a manual research scan, and a new-candle scan trigger. Scans require a fresh snapshot, a recent healthy provider check, and no candle-integrity errors; accepted scans run the existing research pipeline and setup engine, displaying structure, regime, evidence, RSI, EMA alignment and setup status. A failed provider refresh preserves the last stored chart and does not launch a scan. All outputs remain research-only.
- Live price-action analysis now excludes the newest stored candle because the provider contract does not yet declare whether it is closed. It reports confirmed swing structure, ATR-clustered support/resistance references and historical OHLC sweep patterns from preceding bars. Setup output is explicitly marked provisional until a closed-bar contract is supplied; the UI shows nearest levels and sweep context. Regression coverage proves extreme changes to the excluded newest candle cannot alter the confirmed analysis.
- A separate setup-context assessment now cross-checks strategy candidates against primary trend, research structure, confirmed-bar structure and higher-timeframe agreement. It distinguishes `context_aligned`, `conflicting_evidence`, `insufficient_context` and `no_candidate`; it never changes strategy scores or lifecycle state. The monitor exposes this qualification and its reasons. One intermediate integration commit failed because a new database read was not mocked in its test; the fixture was corrected in a subsequent commit. The latest branch CI is green at 546 passing tests.
- Test totals must always be reported from one clean run on one commit. Never sum counts from divergent branches or overlapping suites.

## Visual monitor integration risks identified for the next implementation pass

- The provider adapter currently normalises OHLCV fields only; it does not map an explicit provider candle-closure field.
- The ingestion normaliser and CSV bridge currently retain OHLCV but discard any closure metadata. The SQLite `market_candles` schema has no closure-state column, so the monitor cannot distinguish a provider-confirmed closed candle from an unknown/forming candle after persistence.
- The market-data import currently uses `ON CONFLICT ... DO NOTHING`. A provider that revises its current candle under the same timestamp/source will not update that stored candle. This is a data-integrity issue for a live visual monitor and must be addressed with a tested, conservative upsert policy.
- These are confirmed code-path gaps from inspection, not assumed provider failures. The next implementation must carry nullable closure state end-to-end, keep unknown distinct from false, preserve CSV compatibility, update revised candles without changing source identity, and prove old SQLite databases migrate safely. Until then, newest-bar analysis remains conservative and provisional.

## Executive assessment

KITT is materially beyond a bare foundation. The repository already contains market-data ingestion and validation, analysis modules, setup lifecycle, historical backtesting and walk-forward evaluation, virtual demo-account services, learning/feedback services, a six-workspace dashboard, runtime diagnostics, research orchestration and durable research-artifact recovery.

The principal remaining risk is **integration and operational proof**, not a shortage of additional research submodules. The next work should close the vertical workflow and verify it with real data and repeatable tests.

## Seven milestones

| # | Milestone | Repository evidence | Status |
|---|---|---|---|
| 1 | Stabilise the foundation | FastAPI application, SQLite initialization, API routers, health/runtime checks, research workers, broad pytest suite, research artifact persistence/recovery | **Implemented; release verification outstanding** |
| 2 | Complete market intelligence | HTTPS JSON provider adapter, CSV import, candle validation, market snapshot, trend/structure/indicators/regime/multi-timeframe analysis, setup generation and lifecycle | **Substantial implementation; provider configuration and end-to-end data validation outstanding** |
| 3 | Complete historical research | Backtest, validation, historical replay, partitioned evaluation, walk-forward windows, comparison, cost-stress and dataset provenance services | **Substantial implementation; full dataset and no-lookahead acceptance outstanding** |
| 4 | Complete demo environment | Persistent virtual account, account-scoped sizing profile, simulated position queue, risk checks, scheduled fresh-candle position marking/closing, ledger, performance and control modes | **Core modules implemented; enabled sizing profiles now govern setup dispatch values, per-cycle consideration caps and concurrent-position limits; full end-to-end and concurrency acceptance outstanding** |
| 5 | Complete learning/evaluation | Learning, feedback, research experiments, evidence governance, strategy registry/versioning, regime attribution and performance statistics | **Substantial implementation; outcome coverage and calibration evidence outstanding** |
| 6 | Complete dashboard | Overview, Market Monitor, Free Setups, Market Analysis, Trading Zone (including sizing-profile tab), Learning & Performance, diagnostics and activity panels | **Six workspaces implemented; schedule and sizing controls added; full backend interaction audit outstanding** |
| 7 | Integrate and release | FastAPI route registration, runtime health, audit trail, persistent schedule worker, CI and supervised deployment template | **CI and deployment guidance implemented; provider-backed end-to-end acceptance and production host configuration outstanding** |

### Milestone 1 — Stabilisation

Acceptance:
- [ ] Run the full Python test suite in Codespaces.
- [ ] Run Python compilation and JavaScript syntax checks.
- [ ] Resolve every failing test; do not mask failures or weaken assertions to obtain a green build.
- [ ] Verify startup/shutdown, SQLite schema initialization, worker leases and restart recovery.
- [ ] Verify API error responses and database behavior under concurrent research requests.

### Milestone 2 — Market intelligence

Acceptance:
- [ ] Configure a trusted HTTPS candle provider or use validated CSV imports.
- [ ] Confirm timestamp ordering, duplicate handling, OHLC consistency, gaps, stale-feed detection and source provenance.
- [ ] Run the full observation → analysis → multi-timeframe → evidence → setup lifecycle using imported data.
- [ ] Verify that setup levels and explanations trace to source candles and strategy versions.
- [ ] Keep missing bid/ask, spread, tick volume and order-book fields explicitly unavailable unless supplied by the provider.

### Milestone 3 — Historical research

Acceptance:
- [ ] Test backtests with known deterministic fixtures and independent expected results.
- [ ] Verify spread, commission, slippage and execution assumptions are explicit and configurable.
- [ ] Verify chronological train/test separation and walk-forward boundaries; prohibit future-data leakage.
- [ ] Report sample size, expectancy, drawdown, profit factor, uncertainty and dataset provenance.
- [ ] Label results as historical research, never as guaranteed future performance.

### Milestone 4 — Virtual demo environment

Acceptance:
- [ ] Create a virtual account and verify its ledger and derived balance/equity.
- [ ] Exercise accepted and rejected simulated position requests through the central queue.
- [ ] Verify virtual fills, price marks, close events, margin calculations and history.
- [ ] Verify the persistent worker marks/closes open virtual positions only from fresh stored market candles, and reports stale/unavailable feeds without changing positions.
- [ ] Verify Monitor Only blocks simulated position creation and Autonomous Demo remains demo-only.
- [ ] Verify risk limits at boundary values and after restart.
- [ ] Verify concurrent position limits under simultaneous queue requests; enforce the final count check and insert in one serialized database transaction.
- [ ] Verify the account-scoped sizing profile persists, respects account leverage ceilings and remains configuration-only until the controlled demo workflow explicitly consumes it.
- [ ] Keep unattended dispatch disabled until the full setup lifecycle, account limits, recovery behavior and audit trail have end-to-end acceptance tests.

### Milestone 5 — Learning and evaluation

Acceptance:
- [ ] Link each evaluated setup to a resolved outcome and its original evidence.
- [ ] Verify performance metrics against deterministic trade fixtures.
- [ ] Segment results by symbol, timeframe, strategy version and market regime where sample size permits.
- [ ] Keep learning outputs as reviewable proposals; no silent strategy mutation.
- [ ] Display sample sizes and avoid presenting statistically weak results as reliable.

### Milestone 6 — User interface

Acceptance:
- [ ] Verify each of the six primary workspaces against its backend endpoints.
- [ ] Verify mobile/tablet layout, loading, empty, stale, error and partial-data states.
- [ ] Verify setup detail, event history, filters and lifecycle actions.
- [ ] Verify Trading Zone values are sourced from the virtual account ledger.
- [ ] Verify sizing-profile load/save, validation errors, empty-account state and tablet layout.
- [ ] Verify diagnostics and activity panels report backend state, not hard-coded health claims.

### Milestone 7 — Release and operations

Acceptance:
- [ ] CI passes on a clean checkout.
- [ ] Document provider configuration, startup, database backup/restore and worker controls.
- [ ] Validate the systemd deployment template on a persistent host; a development Codespace is not an always-on production host.
- [ ] Run an end-to-end acceptance sequence using a deterministic fixture dataset.
- [ ] Verify secrets are environment-only and never committed.
- [ ] Confirm all external routes and dashboard labels clearly state research/demo-only operation.
- [ ] Record known limitations and release version.

## Immediate execution order

1. Stabilise and run the complete test suite.
2. Configure a real, trusted data source or import a verified dataset.
3. Execute one complete research cycle and inspect its artifacts.
4. Backtest that same dataset with explicit transaction-cost assumptions.
5. Generate and lifecycle-track research setups.
6. Create a virtual account and verify the demo ledger with controlled simulations.
7. Reconcile Learning & Performance metrics with the resulting historical/demo records.
8. Perform a UI/API walkthrough and then deploy only after acceptance.

## Known operational requirements

- Market-data provider: the built-in `http_json` adapter requires an HTTPS endpoint configured with `KITT_MARKET_DATA_URL`; no provider is configured by default.
- Local state: SQLite data is stored under `storage/`; back up the database before destructive maintenance.
- Research workers: controlled by `RESEARCH_WORKERS_ENABLED`, `RESEARCH_WORKER_COUNT`, `RESEARCH_WORKER_POLL_SECONDS` and `RESEARCH_WORKER_SHUTDOWN_SECONDS`.
- Dashboard: `/dashboard/v2`.
- API schema: `/docs`.
- Runtime diagnostics: `/runtime-api/health`.
- Activity records: `/activity-api/events`.
- Broker execution: not implemented and disabled. This is not a remaining milestone to activate.

## Definition of complete

KITT is ready for its first research/demo release only when a clean install can ingest a verified dataset, run and persist an explainable research cycle, generate and track a setup, evaluate the same dataset without look-ahead leakage, simulate a virtual position through risk controls, reconcile performance metrics, and present the complete state in the dashboard — with CI and documented recovery procedures passing.

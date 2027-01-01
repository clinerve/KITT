# KITT completion roadmap

**Branch reviewed:** `batch-11-integration`  
**Baseline commit:** `460053b97b1817d24d0286c028ec7c8473cc5278`  
**Review date:** 2026-12-10  
**Purpose:** track the seven product milestones against repository evidence and prevent further expansion of low-priority infrastructure while the end-to-end product is being validated.

This is an implementation audit, not a claim that the product has passed runtime acceptance. Source files and route registrations were inspected. The full Codespaces test suite and real-provider ingestion were not executable from this repository review.

## Current architecture supersession — 2026-12-30

This document is a historical audit from 2026-12-10. Its descriptions of the
then-missing broker execution path, separate DEMO/LIVE account namespaces and
future broker adapter are historical findings, not the current branch design.
Do not use those sections as current implementation instructions.

The current KITT architecture has exactly two account spaces:

1. **DEMO ACCOUNT** — KITT's internal virtual/paper ledger. It does not require
   an MT5 connection.
2. **LIVE ACCOUNT** — one broker-connected workspace following the currently
   authenticated MT5 account. MT5 reports whether that account is DEMO or REAL.

Broker DEMO and REAL are MT5 account modes, not separate KITT workspaces,
profiles, strategy/session systems or execution implementations. They share
the same entry engine, position management, exit coordinator, execution queue,
ownership model and risk calculations. Account switching is distinct from a
DEMO/REAL mode change: changing broker/account/server/terminal identity must
use the guarded release process and must not bypass flat-position, Algo
Trading-off or command-reconciliation requirements.

The current engineering branch is
`kitt/quick-intrabar-equity-target-engine`, with active integration work in
PR #15. The unified EA input `EnableBrokerOrderExecution` remains OFF during
development and validation. CI success does not prove MetaEditor compilation
or Headway-Demo runtime lifecycle acceptance. Those remain external release
gates. This addendum supersedes conflicting architecture statements below;
the dated audit findings remain as historical context only.

## Validation and branch baseline — 2026-12-10

- Active integration line: `batch-11-integration`. Keep advancing the existing KITT workspace and runtime on this branch; do not replace it with the smaller parallel `main` implementation.
- Latest completed full GitHub Actions run on this branch: commit `1131d63d97ef6c1674dd907c97643c54282bfd71`; **548 passed** in 78.76 seconds. Python compilation, all dashboard JavaScript syntax checks and `git diff --check` passed. Workflow run: https://github.com/clinerve/KITT/actions/runs/48558491140 (run 90); job completed successfully. The prior FastAPI lifecycle deprecation warnings are no longer present in the test output.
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

## Confirmed architecture audit and target workflow — 2026-12-10

### Current implementation facts

- The active branch is `batch-11-integration`; keep all work here and leave divergent `main` untouched.
- The provider layer currently contains one generic `http_json` adapter. It reads a configured HTTPS JSON candle endpoint; no endpoint is configured by default.
- The live feed service validates and persists EURUSD/XAUUSD candles. The Market Monitor polls at 60-second intervals while open; this is not a tick stream or a guaranteed always-on service.
- Provider normalization currently drops candle-closure metadata. The SQLite candle table has no closure-state field. Re-importing a candle with the same source and timestamp currently does nothing rather than updating a revised candle.
- DEMO has a separate virtual account, positions and ledger. It supports virtual balance/equity, margin, simulated positions, closing and realized P&L. Demo performance reporting reads closed virtual positions.
- The current learning observation service reads the separate historical execution tables (`execution_trades`), not the `kitt_demo_positions` ledger. Therefore demo outcomes are not yet proven to feed the same learning pipeline. This is a material end-to-end gap.
- Trading control currently permits only `MONITOR_ONLY` and `AUTONOMOUS_DEMO`. The LIVE environment is explicitly `NOT_CONNECTED`; no broker adapter, live order submission, fill reconciliation or LIVE risk gate exists in the current branch.
- The existing environment response already expresses the intended shared-intelligence / isolated-account contract. Extend that contract; do not create a second dashboard or duplicate intelligence engine.

### Required target workflow

1. **One market-data layer:** ingest verified EURUSD and XAUUSD data, preserve source/timeframe/timestamp and candle-finalization metadata, update revised forming candles safely, detect gaps/staleness and expose provider health.
2. **One shared research pipeline:** run the existing analysis, multi-timeframe context, research evidence and setup lifecycle against the selected validated market snapshot.
3. **DEMO environment:** route approved candidates only through the virtual account queue; update the virtual ledger and positions; record every completed demo outcome into learning observations.
4. **LIVE environment:** add a broker adapter boundary and a distinct LIVE account namespace. Reuse shared market intelligence, but require separate account state, credentials, risk checks, order idempotency, order/fill/position reconciliation, audit history and a deliberate LIVE permission gate.
5. **Mode bridge:** expose DEMO/LIVE selection in the existing Trading Zone. Switching must not transfer balances, positions, credentials or histories. LIVE must fail closed when disconnected, stale, unauthenticated, or unreconciled.
6. **Learning and governance:** DEMO outcomes become observations; strategy changes remain proposals requiring validation and explicit promotion. LIVE outcomes, if ever enabled, must be separately labelled and never silently mixed with DEMO statistics.

### Execution order (one integrated sequence, no architecture duplication)

A. Close market-data integrity: nullable candle-finalization metadata end-to-end, safe SQLite migration, revision-aware upsert, timestamp/gap/staleness validation and regression tests.

B. Close DEMO-to-learning integration: derive immutable learning observations from closed virtual positions, preserve source/setup/strategy context, make ingestion idempotent, and test the full DEMO lifecycle from candidate to outcome to learning record.

C. Complete environment contract and bridge scaffolding in existing Trading Zone/control APIs: explicit DEMO/LIVE states, isolated account records, capability reporting, audit events and fail-closed switching.

D. Implement a broker-specific adapter only after the target broker/API contract is selected. The generic interface can be prepared first, but a real connection cannot be truthfully marked complete without broker sandbox validation, authentication, account reconciliation, order lifecycle tests and user-supplied credentials kept out of source control.

E. Run full CI and end-to-end acceptance on this branch. Never enable unattended LIVE operation merely because unit tests pass.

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
- Broker execution: authenticated MT5 command transport and guarded EA-side DEMO/Live code paths exist, but end-to-end broker runtime acceptance is still pending. LIVE order submission remains disabled and unarmed.

## Definition of complete

KITT is ready for its first research/demo release only when a clean install can ingest a verified dataset, run and persist an explainable research cycle, generate and track a setup, evaluate the same dataset without look-ahead leakage, simulate a virtual position through risk controls, reconcile performance metrics, and present the complete state in the dashboard — with CI and documented recovery procedures passing.


## Integration branch update — 2026-12-13

This update supersedes any earlier 2026-12-10 statements below where they describe broker-bridge capabilities as wholly absent. The older audit is retained as historical context.

### Current source-level integration state

- The integration branch now includes an authenticated MT5 telemetry boundary, broker-profile binding to the exact broker/account/server identity, heartbeat persistence, candle synchronization, signal polling/acknowledgement, and guarded execution-command polling/acknowledgement.
- Quick and Long ownership are represented separately. The Long position ledger uses broker/account/server-scoped identity, and heartbeat recovery checks use complete account/position snapshots, fresh quotes, fresh closed candles, execution-command reconciliation, and strategy-owner reconciliation before allowing new-position recovery.
- Market-session state is persisted separately from feed health. A closed session must block new entries; it must not be interpreted as proof that an existing broker position has closed.
- The API's generic `POST /orders` route remains explicitly disabled. The presence of authenticated telemetry or command transport is not proof that broker order execution is ready or authorized. All live execution permissions must remain unarmed unless the user explicitly authorizes a separately reviewed live rollout.
- DEMO virtual-ledger execution and broker-terminal DEMO command delivery are distinct paths and must not be conflated in performance reporting or account state.

### Current runtime acceptance blocker

- On 2026-12-13, the user's MT5 terminal continued to report HTTP 409 for the telemetry heartbeat after the freshly compiled EA binary was copied into the active MT5 Experts directory and its SHA-256 hash was verified against the source build.
- The latest observed Experts log still omitted the newly added `response=` diagnostic field. The backend rejection reason therefore remains unconfirmed. Do not change credentials, account binding, server identity, or security settings based on speculation.
- The next local acceptance step, when the user's PC is available, is to refresh/re-attach the EA and capture the complete heartbeat rejection line. No claim of a healthy authenticated terminal connection or end-to-end broker recovery acceptance should be made until a successful heartbeat and matching account snapshot are observed.

### Remote work permitted while the PC is unavailable

Continue source review, deterministic regression tests, documentation, and GitHub Actions validation on `batch-11-integration`. Do not claim MT5 runtime validation, do not enable live order submission, and do not ask the user for routine local checks that can be performed by remote CI.


### Integration branch update — 2026-12-13 (position continuity)

- Added a persistent `position_identifier` to MT5 MODIFY/CLOSE command records and command payloads. The mutable position ticket remains recorded for audit and compatibility.
- The MT5 EA now resolves the current broker ticket from `POSITION_IDENTIFIER` immediately before position management, then rechecks symbol, magic number and exact comment ownership before mutation.
- Broker reconciliation for MODIFY/CLOSE now uses the stable identifier when available. Existing legacy commands without it are not silently redelivered: queued commands expire, while delivered commands are quarantined as UNKNOWN for broker-history reconciliation.
- Retry deduplication is keyed by stable position identity, with a narrow compatibility fallback for pre-migration rows that have no stable identifier.
- GitHub Actions run 1139 passed: Python compilation, full test suite (1,030 passed), dashboard JavaScript validation and patch-whitespace validation.
- The EA source change has not yet been compiled in MetaEditor or exercised against a live MT5 terminal. Local runtime acceptance remains pending PC availability. Keep live order submission disabled.


### Integration branch update — 2026-12-13 (Long aggregate-risk reservations)

- Unresolved Long OPEN commands in `UNKNOWN` state now remain in pending position counts and aggregate risk reservations even after their original command expiry timestamp. Expiry does not prove that a broker order was not filled.
- Same-symbol duplicate protection likewise treats unresolved UNKNOWN OPEN commands as active until broker reconciliation resolves them.
- New Long entries now require an explicitly complete, non-truncated broker position snapshot before calculating aggregate open risk. This prevents omitted positions from reducing the risk total.
- Regression coverage added for expired UNKNOWN exposure reservations and truncated position snapshots.
- GitHub Actions run 1147 passed, including Python compilation, full test suite, dashboard JavaScript validation and patch-whitespace validation. Test summary: 2026-12-13T08:10:57.4803242Z 1034 passed in 82.49s (0:01:22).
- Live order submission remains disabled; EA/MT5 runtime acceptance is still pending local terminal availability.



### Integration branch update — 2026-12-13 (aggregate risk and margin enforcement)

- Long entry risk aggregation now validates every unresolved OPEN command's stored risk-cash and estimated-margin reservation. Missing, zero, negative or non-finite reservation data blocks new entries instead of reducing the aggregate.
- Aggregate margin now includes every still-pending Long OPEN command in addition to broker-reported free margin, which already reflects current open positions. New entries are rejected if pending plus proposed margin exceeds 50% of the current free-margin snapshot.
- UNKNOWN Long OPEN commands remain reserved after command expiry until broker reconciliation resolves them; queued/delivered commands are counted while unexpired.
- Long entry sizing requires a complete, non-truncated position snapshot so the open-risk total cannot omit positions.
- Regression coverage added for expired UNKNOWN risk reservations, aggregate pending margin overcommit, malformed reservations, and incomplete position snapshots.
- GitHub Actions run 1150 passed: 1,036 tests passed, plus Python compilation, dashboard JavaScript validation and patch-whitespace validation.
- Long ledger reconciliation now has a service-level fail-closed contract: callers must explicitly pass verified deal-history completeness, independently of the complete-position-snapshot flag. The heartbeat route passes this only after the forward history and independent 90-day audit-lane checks succeed; direct callers default to blocked.
- A complete position snapshot that omits a previously open ledger position is not sufficient by itself to mark reconciliation complete. The ledger now requires positive exit-volume and zero-residual evidence for every vanished open position; positions whose opening history has aged out of the retained window remain explicitly held and block Long recovery.
- The Long broker position ledger is currently a separate accounting store. Its verified closed outcomes are not yet ingested into the internal DEMO learning records or virtual-demo performance reports. Keep broker Long results separately labelled; do not mix them into virtual DEMO or generic historical execution statistics until a dedicated account-scoped outcome pipeline is implemented and tested.
- LIVE order submission remains disabled; EA/MT5 runtime acceptance remains pending local terminal availability.


### Integration branch update — 2026-12-13 (Long stop-risk accuracy)

- Long aggregate risk now counts only adverse distance from entry to the current protective stop. A BUY stop above entry or SELL stop below entry locks in price profit and contributes zero remaining stop-loss exposure; absolute-distance accounting previously over-reserved risk in those cases.
- Missing, non-finite, zero, or unsupported position/instrument facts still fail closed. Broker tick-value loss is preferred, with the broker tick-value field used only as the existing compatibility fallback.
- Added direct regression coverage for adverse BUY/SELL exposure, profitable-side stops, MT5 numeric position types, and malformed broker facts.
- This is a risk-accounting correction only; it does not alter position size, remove margin limits, or enable Live execution.
- LIVE order submission remains disabled; MT5 runtime acceptance remains pending local terminal availability.


### Integration branch update — 2026-12-13 (legacy Long ticket identity audit)

- GitHub Actions run 1168 passed on commit 3973311: 1,046 tests passed; Python compilation, dashboard JavaScript validation and patch-whitespace validation also passed.
- Audited the Long position ledger's transition from mutable MT5 position tickets to stable POSITION_IDENTIFIER keys. Current reconciliation uses the stable identifier for open-position and deal-history matching; it does not guess a mapping from an older ticket-only ledger row.
- Added regression coverage for a legacy ticket-keyed open row when MT5 now reports a different current ticket and stable position identifier. The old row must remain OPEN without verified exit evidence, and the unresolved record must keep closure accounting non-complete. This deliberately blocks recovery rather than silently migrating or closing an ambiguous position.
- Legacy ticket-only records that cannot be linked by verified broker evidence require explicit review; do not auto-merge them based on symbol, direction, volume, entry price or proximity.
- LIVE order submission remains disabled; MT5 runtime acceptance remains pending local terminal availability.


### Integration branch update — 2026-12-13 (execution disconnect recovery audit)

- Audited the full command lifecycle across backend polling, terminal leasing, EA execution, acknowledgements and broker-history reconciliation.
- A delivered command remains leased to the original terminal instance. Re-polling from that same installation returns the same command identity; the EA's terminal-persistent write-ahead marker and broker position/order/history-comment checks prevent a second order submission after a lost response or terminal restart.
- Once delivery times out, the backend transitions the command to UNKNOWN. UNKNOWN commands are not included in the delivery poll and cannot be taken over or acknowledged by a different terminal. They remain unresolved until the original terminal reports a late result or broker-side evidence resolves the command.
- The EA writes and flushes its idempotency marker before OrderSend. A marker hit or existing broker order/position/history match returns UNKNOWN for reconciliation instead of submitting again. Position-management commands use the same write-ahead pattern after stable POSITION_IDENTIFIER and ownership checks.
- Added regression tests proving that an expired UNKNOWN command cannot be leased to a replacement terminal and that MQL5 write-ahead/broker-evidence guards execute before OrderSend.
- This is a source-contract and deterministic test audit only. MetaEditor compilation and MT5 broker-runtime acceptance still require the user's PC; no broker execution was performed.
- LIVE order submission remains disabled. Do not clear terminal markers or manually reset UNKNOWN commands to QUEUED; reconcile or explicitly review the broker evidence first.


### Integration branch update — 2026-12-13 (write-ahead marker verification)

- Tightened the EA order-submission boundary: both OPEN and position-management commands now verify that the marker write succeeded and that the marker is present after flushing. If persistence cannot be verified, the EA reports UNKNOWN and does not call OrderSend.
- Extended the broker-side duplicate check to inspect executed deal comments in addition to current positions, active orders and historical orders. This improves detection when a prior order has already filled and is no longer active.
- Added source-contract tests for marker persistence ordering and deal-history duplicate detection.
- This is a source-level safeguard; actual MetaEditor compilation and broker-terminal behavior still require local MT5 acceptance. LIVE order submission remains disabled.


### Integration branch update — 2026-12-13 (partial-close outcome handling)

- Corrected the MT5 EA acknowledgement path for partial position closes. A TRADE_RETCODE_DONE_PARTIAL response for a CLOSE command is now acknowledged as UNKNOWN, not EXECUTED, because the broker-confirmed fill may be smaller than the requested close volume.
- The command remains quarantined until broker deal-history reconciliation aggregates fills for the exact command suffix, stable position identity and ownership magic/comment, and proves the requested close volume was completed. Insufficient or ambiguous evidence leaves it UNKNOWN and blocks an unsafe retry.
- Full position-management completion remains acknowledged only for a final DONE response; non-final/uncertain broker results remain UNKNOWN.
- Added EA source-contract tests for partial-close quarantine and non-final response handling. Existing backend tests already verify that multiple partial close deals can aggregate to the requested volume, while insufficient volume and mixed position identities remain unresolved.
- This is source/test validation only. MetaEditor compilation and MT5 broker-runtime acceptance remain pending PC availability. LIVE order submission remains disabled.

### Integration branch update — 2026-12-13 (verified Long outcome learning)

- Added a dedicated `long_learning_records` store. It is scoped by profile, broker, account ID, server and stable MT5 position identifier; it is not merged into virtual DEMO learning or generic historical execution.
- Only CLOSED rows from the Long position ledger are eligible, and ingestion runs only when the current broker reconciliation reports complete closure accounting. Open, partial, ambiguous and unresolved outcomes are excluded.
- Ingestion is idempotent for an unchanged outcome fingerprint. If broker history later corrects P/L or costs, a new version is recorded and the previous version is retained with `is_current=0`; the corrected version becomes current.
- DEMO and REAL broker-origin outcomes carry an explicit account mode. This is an observation/audit pipeline, not permission to submit orders or an automatic strategy mutation mechanism.
- Added regression tests for idempotency, account isolation, corrected-outcome versioning and rejection of unknown account modes.
- GitHub Actions validation is pending for this change. LIVE order submission remains disabled; MT5 runtime acceptance remains pending local terminal availability.

### Integration branch update — 2026-12-13 (original Long trade volume)

- Added a persistent `original_volume` field to the Long position ledger, distinct from the current remaining `volume`. New records preserve the original entry size across partial exits and netting updates.
- Existing databases receive a backward-compatible additive migration. Historical rows are assigned an explicit unknown value (zero) rather than guessing original size from a possibly partial remaining volume. If later complete closure history proves the original entry volume, reconciliation can safely backfill that value.
- Long learning observations use original volume and exclude legacy rows where original size cannot be proven. This prevents training features from misrepresenting trade size.
- Added regression coverage confirming a 0.10-lot opening position remains recorded as 0.10 after a 0.04 partial exit leaves 0.06 open.
- GitHub Actions validation is pending. LIVE order submission remains disabled.

### Integration branch update — 2026-12-13 (management deal replay protection)

- Close-command reconciliation now requires non-empty broker deal tickets. Repeated copies of the same deal ticket under a command suffix invalidate that command's evidence instead of adding the duplicated volume.
- This prevents a replayed or duplicated history row from falsely satisfying a requested partial/full close volume.
- Added regression coverage: a duplicated 0.06-lot close deal cannot be counted twice to confirm a 0.10-lot close; the command remains UNKNOWN pending unambiguous broker evidence.
- The preceding original-volume migration compiled successfully; its full test run is still in progress. Current duplicate-deal regression validation is pending.
- LIVE order submission remains disabled.

### Integration branch update — 2026-12-13 (partial-fill lifecycle)

- Execution acknowledgements that report EXECUTED but contain less than the requested OPEN or CLOSE volume are now persisted as UNKNOWN, retaining the reported partial fill details and reconciliation requirement.
- Broker reconciliation will not promote an OPEN command to EXECUTED until confirmed entry volume reaches the requested command volume. CLOSE retains its requested-close-volume check.
- Session-owned entry deal aggregation now requires non-empty, unique broker deal tickets. Duplicate or malformed matching deal evidence is treated as ambiguous rather than inflating the confirmed fill.
- Added a regression test proving a partial OPEN acknowledgement and matching partial broker deal remain UNKNOWN.
- LIVE order submission remains disabled. Full CI for the latest code commits is pending.

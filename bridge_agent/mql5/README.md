# KITT MQL5 Connector

This Expert Advisor is KITT's only broker-account gateway: it reads broker/account identity and trading data from the connected MT5 terminal and obtains HMAC signatures from the local Windows signer. KITT has no direct Headway/Exness account API. KITT has exactly two account spaces: the internal virtual DEMO account, which does not require MT5, and one broker-connected LIVE workspace. The connected MT5 account reports its mode as DEMO or REAL. Both modes use the same entry, position-management, exit, command-queue, ownership, session and risk implementations. Account mode is telemetry, not a separate workspace or permission profile.

## What it sends

- Account login/server identity and terminal connectivity.
- Account currency, balance, equity, used margin, free margin and leverage, only when the configured account identity matches.
- Bid/ask snapshots, account leverage, and broker-provided symbol specifications for EURUSD and XAUUSD, including contract size, profit/loss tick values, volume bounds/step and profit/margin currencies. Directional margin per lot is calculated by MT5's non-executing `OrderCalcMargin` function for both BUY and SELL.
- Read-only open-position snapshots for those two instruments, including ticket/position identity, direction, volume, open/current price, floating profit, swap, stop/target, magic number and comment.
- Recent trade-deal history for those two instruments, including position identity, entry/exit classification, profit, commission, swap, fee, magic number and comment. The default lookback is 2160 broker-server hours (90 days), capped at the latest 500 deals.
- Closed candles for M1, M5, M15, M30, H1, H4, D1 and W1.
- HMAC-SHA256 signed heartbeats, with timestamp and one-use nonce, signed by the local Windows agent and sent to KITT's existing `/live-api/profiles/{profile_id}/bridge/heartbeat` route.

It deliberately does not send broker passwords or investor passwords. Log in
inside MT5 first; the EA reads the authenticated terminal session. Broker entry
submission requires the unified `EnableBrokerOrderExecution` switch, which is
`false` by default, plus exact broker, login, server and terminal identity
matches and the backend's strategy, session, risk and freshness checks. The same
switch and execution path apply to MT5 DEMO and REAL accounts. Legacy
`EnableDemoOrderExecution`, `EnableLiveOrderExecution` and
`EnableLiveLongExecution` inputs are compatibility-only and do not authorize
orders. The EA and local signer discover the broker, account login and server
from MT5; KITT still enforces the server-side profile/account binding.

## Compile and attach

The repository includes a PowerShell compile helper that locates MetaEditor,
runs a command-line compile, checks the compiler log for zero errors, and
verifies that the EX5 output exists. From the KITT repository root, run:

```powershell
powershell -ExecutionPolicy Bypass -File .\bridge_agent\mql5\compile.ps1
```

If MetaEditor is installed in a non-standard location, pass its exact path:

```powershell
powershell -ExecutionPolicy Bypass -File .\bridge_agent\mql5\compile.ps1 -MetaEditorPath "C:\Path\To\metaeditor64.exe"
```

The compile log is written to the Windows temporary directory. Compiled
`.ex5` files are ignored by Git and must not be committed.

You can also compile manually:

1. Open MetaTrader 5 and press F4 to open MetaEditor.
2. In the KITT repository, open
   `bridge_agent/mql5/KITT_Telemetry_Bridge.mq5`.
3. Compile it in MetaEditor. Resolve any compiler diagnostic before attaching.
4. In MT5, open Tools -> Options -> Expert Advisors.
5. Enable **Allow WebRequest for listed URL** and add the exact KITT base URL.
   For the current local setup, add `http://127.0.0.1:8000` (KITT API) and the signer URL assigned to the single Live workspace (`http://127.0.0.1:8765` for the current default profile). For a remote KITT deployment, add the HTTPS API origin as well.
6. Attach the EA to one chart. It can report both canonical symbols; the chart
   symbol does not change the two-instrument scope.

## Inputs for the current local Headway-Demo setup

- `ApiBaseUrl`: `http://127.0.0.1:8000`
- `ProfileId`: `default`
- `AgentBaseUrl`: `http://127.0.0.1:8765` (local signing agent).
- Broker, account login and server: discovered automatically from the active MT5 terminal; no manual EA inputs.
- `EurUsdSymbol` and `XauUsdSymbol`: exact Market Watch symbols. Defaults
  are `EURUSD` and `XAUUSD`.
- Broker-server UTC offset is detected dynamically from MT5 server time and UTC. The EA stops sending telemetry if it cannot determine a plausible offset.
- `HeartbeatSeconds`: 15 (telemetry cadence; independent of signal polling).
- `CandleSyncSeconds`: 60.
- `SignalPollSeconds`: 2 (allowed range 1–120 seconds). A one-second EA scheduler keeps signal polling independent from the slower telemetry heartbeat.
- `EnableBrokerOrderExecution`: `false` by default. This is the single account-mode-agnostic MT5 broker-entry switch. Keep it OFF during development and validation; enabling it requires an explicit operator decision after telemetry, compilation and controlled broker testing.
- `EnableDemoOrderExecution`, `EnableLiveOrderExecution` and `EnableLiveLongExecution`: legacy compatibility inputs; ignored by the unified execution gate.
- `ExecutionPollSeconds`: 2 (allowed range 1–120 seconds).
- `MaxExecutionSlippagePoints`: 20 (allowed range 0–100).
- `KittMagicNumber`: `6121101` (positive identifier used to tag KITT orders).
- `CandleHistoryBars`: 300.
- `DealHistoryLookbackHours`: 2160 (90-day bootstrap; allowed range 1–2160 hours).

The EA rejects disconnected or unsupported broker accounts, unsafe timing values, and non-HTTPS remote API URLs. The local signer validates the active MT5 identity and signs only allowlisted bridge routes.

## Single broker-connected LIVE workspace and account switching

KITT maintains exactly one broker-connected LIVE workspace. The default profile (`default`) is the current single workspace and uses the local signer on loopback port `8765`. The connected MT5 terminal supplies the active broker, account login, server, terminal fingerprint and account mode. MT5 DEMO and REAL accounts are both valid account modes for the same workspace and share the same backend and EA execution implementation. A DEMO-to-REAL mode change on the same authenticated broker/account/server/terminal does not create a new workspace or require a new strategy/session path.

The signer verifies the SHA-256 terminal-data-path fingerprint reported by the EA on discovery, heartbeat and execution requests. Keep the API and signer on the same Windows machine as the connected MT5 terminal for the current local setup. Example:

```powershell
.\bridge_agent\start-kitt-local.ps1 -ProfileId default -SignerPort 8765 -TerminalPath "C:\Program Files\MetaTrader 5\terminal64.exe"
```

A different broker, account, server or terminal identity is an account switch, not an account-mode change. Use the dashboard's guarded **Release this account for switching** flow before pairing another identity. The existing release checks require the prior account to be flat, Algo Trading disabled, and outstanding or uncertain commands reconciled before releasing its binding. Do not bypass these checks or run two competing Live profiles. A profile is not considered connected merely because its signer starts; it becomes paired only after signed discovery from the selected terminal and verification against the persisted binding.

## Remote connectivity model

The EA initiates outbound HTTPS requests from the MT5 terminal to KITT. No
inbound port needs to be opened on the PC, and the broker terminal does not
need to accept public internet connections.

- **Current low-cost stage:** run the KITT API on the Windows PC and use
  `http://127.0.0.1:8000`. The PC and MT5 terminal must remain on.
- **Later cloud stage:** deploy KITT's persistent Python API/worker on a
  secured host, configure a dedicated HTTPS URL, and point the EA at that URL.
  The local signer must remain running on the same Windows machine as MT5. The EA can relay telemetry to a remote HTTPS KITT API while the terminal and signer run on a Windows VPS or another always-on Windows machine.
- Supabase may later store user identity, configuration, history and dashboard
  state; it does not replace the persistent Python research worker or MT5
  terminal.

Do not expose a local HTTP API to the public internet. Use HTTPS for remote
connectivity, a unique high-entropy bridge secret per KITT installation, firewall
restrictions, and secret rotation after any suspected disclosure. All profile
signers in this local installation currently use the same bridge secret.

## Shared signal delivery and broker execution command API

The API now exposes two additional signed POST routes:

- `/live-api/profiles/{profile_id}/bridge/signals/poll` with JSON
  `{"limit":10,"terminal_id":"<EA-generated terminal fingerprint>"}`. The limit is 1–20. The response contains account-scoped
  signals and a delivery count. A delivered signal is returned again until it
  is acknowledged, so a transient lost response does not silently lose it.
- `/live-api/profiles/{profile_id}/bridge/signals/ack` with JSON
  `{"signal_id":"...","terminal_id":"<EA-generated terminal fingerprint>","outcome":"RECEIVED","reason":""}`. Outcomes are
  `RECEIVED` or `REJECTED`; acknowledgements are idempotent and scoped to
  the same profile.

Both routes use the existing timestamp, one-use nonce and HMAC-SHA256 request
signature headers. The signature canonical string includes the exact HTTP
method, URL path and raw JSON request body. The API refuses polling and
acknowledgement unless the profile has a fresh authenticated MT5 connection
whose broker, account and configured server identity match its selected
binding. The same account-bound signal delivery contract provides read-only signals to the authenticated MT5 account in the single Live workspace. Receiving or acknowledging a signal never authorizes an order. DEMO and REAL accounts use the same signed command-polling and acknowledgement contract; order submission remains subject to the unified EA switch and backend strategy/session/risk gates.

Signal publication is an internal operation, not a public HTTP endpoint. The
publisher requires an explicit upstream risk-approval flag and approval
reference, a non-expired setup, a valid stop-loss side, and the matching
`mt5_ea:{broker}:{account_id}` market-data source. Duplicate publication for
the same profile/setup returns the original signal. This is a delivery
contract only: receiving or acknowledging a signal does not authorize or
submit a broker order.

The EA polls an approved signal after a successful heartbeat, validates account identity, instrument, direction, risk approval, stop geometry and expiry, then sends a signed `RECEIVED` or `REJECTED` acknowledgement. Signal delivery is read-only. After a signal is acknowledged, the shared command queue may deliver risk-sized commands to the authenticated MT5 account, whether MT5 reports DEMO or REAL. Signal acknowledgement alone never authorizes order submission.

## Unified MT5 execution channel (broker DEMO and REAL)

The EA includes `KITT_DemoExecution.mqh`, which polls the authenticated
`/bridge/execution/poll` endpoint separately from signal delivery and telemetry.
Each command is leased to a terminal-instance ID derived by SHA-256 from the local terminal data path; another MT5 terminal instance cannot claim or acknowledge that command.
The server creates commands only after the approved signal has been received,
rechecks the setup and quote, and sizes volume using the configured backend risk
policy and broker tick-value-loss, tick size, volume step and margin metadata.
Commands are bound to the matching fresh authenticated MT5 account in the
single Live workspace. DEMO and REAL accounts use the same risk calculation and
command implementation. If broker minimum volume would exceed the permitted
risk budget, no command is sent.

Before `OrderSend`, the EA independently checks the expected account mode, terminal and
account trade permissions, exact account/server identity, command expiry,
entry-price drift, symbol trade mode, volume constraints, current broker
loss-tick value against the approved cash-risk ceiling, SL/TP stop geometry,
free margin and MT5 `OrderCheck`. Netting/exchange accounts are prevented from
opening another position on a symbol that already has an open position. It writes a persistent terminal global-variable
marker before `OrderSend`; uncertain outcomes are reported as `UNKNOWN` and are
not automatically retried. This prevents duplicate submission after a lost
response, but uncertain cases require broker reconciliation.

`EnableBrokerOrderExecution` is **false by default**. New entries on either MT5 DEMO or REAL require this unified switch, exact broker/login/server/terminal checks, fresh telemetry, valid risk sizing and the backend's active strategy/session gates. Legacy mode-specific switches are ignored. Position MODIFY/CLOSE is handled by the shared broker position-management path and is not made dependent on the new-entry switch; it still requires verified ownership, a complete broker snapshot, authenticated identity and broker-side validation.

## Quick and Long Trading command compatibility

The same MQL5 execution transport supports both BUY and SELL market orders and preserves distinct backend ownership prefixes:
- `KQ` identifies a Quick Trading session position.
- `KL` identifies an unattended Long Trading position.

Both prefixes are extended with a command-specific suffix before submission, then preserved on broker-side close requests so MT5 history can be reconciled to the correct strategy owner. The generic command poll and position manager do not impose a Quick-only strategy rule.

Long Trading uses the same MT5 signal and execution transport on broker DEMO and REAL accounts. When the profile's Long runtime is active, the candle-sync publisher assigns newly approved signals to the LONG owner; otherwise it preserves the QUICK owner. The Long scheduler queues only acknowledged LONG signals, using a persistent account-bound magic number/comment identity and independent position and aggregate-risk limits. Heartbeats reconcile Long-owned positions and deal history into the Long position ledger. Enabling the EA alone does not activate broker Long Trading.

## Validation boundary

Automated CI checks the Python command lifecycle and static MQL5 contracts, but
cannot compile MQL5 or prove broker execution. MetaEditor compilation and
controlled MT5 Demo tests remain mandatory before enabling the EA input.

The MQL5 source must be compiled in MetaEditor and its signed heartbeat verified
against a local KITT instance as the sole MT5 terminal connector.
This repository's automated CI cannot compile an MQL5 Expert Advisor; a
successful Python test suite is not evidence that MetaEditor compilation or
broker-terminal integration has passed.


## Broker position management (MT5 DEMO and REAL)

The authenticated `/bridge/positions/manage` endpoint queues `MODIFY` or `CLOSE` commands only against an open KITT-managed position on the verified MT5 account, whether its reported mode is DEMO or REAL. `MODIFY` requires a tighter stop-loss and preserves the existing take-profit unless a valid replacement is supplied. `CLOSE` supports partial or full volume subject to the broker minimum and volume step. The EA rechecks the position ticket, KITT magic number/comment, direction, fresh quote, stop geometry, close volume and broker `OrderCheck` before sending the request. Commands are write-ahead marked to prevent blind retries. Uncertain stop modifications are reconciled against the next position snapshot; uncertain closes are reconciled against MT5 deal history. MT5 DEMO and REAL accounts use the same signed command polling and acknowledgement flow for protective position management. The EA's unified new-entry switch does not disable verified position protection or closure.


## Quick broker-session lifecycle

Broker-bound Quick sessions use the `BROKER_EXECUTION` session mode for authenticated account binding, P/L reconciliation and session-scoped entries on the single Live workspace. The scheduler processes these sessions every five seconds: it calculates realised plus floating P/L after commissions, fees and swaps, transitions the session to CLOSING at its profit target or its individually calculated session deadline, and queues full-close commands only for positions matching that session's exact MT5 magic number and comment tag. Close commands preserve the session magic and append a short command identifier to the session comment so the resulting deal can be reconciled into the correct session P/L. Duplicate outstanding close commands are not re-issued. A session is marked complete only after a fresh broker snapshot confirms that no session-owned positions remain.

Quick sessions also expose an optional 30% per-position peak-net-profit protection setting. It is captured when each session starts and cannot be changed for an already-running session. When enabled, KITT tracks each owned position's highest verified net floating profit and closes if profit retraces to 30% of that peak. It remains OFF by default. Position profit decisions require complete authenticated deal history and a verified remaining exit-cost estimate; when those costs cannot be established, KITT fails closed on profit-target attribution rather than assuming zero costs. Protective broker stops and independently verified session-deadline closure remain separate controls.

The local API also exposes POST /quick-api/sessions/{session_id}/process for an immediate reconciliation/management cycle. This process endpoint reconciles session state and runs the same safe entry/management cycle as the scheduler. The scheduler automatically queues a session-owned entry from an acknowledged, unexpired KITT signal while the session remains RUNNING; the `POST /quick-api/sessions/{session_id}/execute-signal` endpoint is also available for an explicit immediate cycle. Quick broker sessions operate on the authenticated account in the single Live workspace, whether MT5 reports DEMO or REAL. Target/deadline handling stops new entries and queues closes only for the session's exact magic/comment identity.

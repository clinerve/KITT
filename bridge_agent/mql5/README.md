# KITT MQL5 Connector

This Expert Advisor is KITT's only account gateway: it reads broker/account identity and trading data from the connected MT5 terminal and obtains HMAC signatures from the local Windows signer. KITT has no direct Headway/Exness account API. Order execution is Demo-only. A REAL account may provide telemetry, but KITT must never submit, modify or close its orders.

## What it sends

- Account login/server identity and terminal connectivity.
- Account currency, balance, equity, used margin, free margin and leverage, only when the configured account identity matches.
- Bid/ask snapshots, account leverage, and broker-provided symbol specifications for EURUSD and XAUUSD, including contract size, profit/loss tick values, volume bounds/step and profit/margin currencies. Directional margin per lot is calculated by MT5's non-executing `OrderCalcMargin` function for both BUY and SELL.
- Read-only open-position snapshots for those two instruments, including ticket/position identity, direction, volume, open/current price, floating profit, swap, stop/target, magic number and comment.
- Recent trade-deal history for those two instruments, including position identity, entry/exit classification, profit, commission, swap, fee, magic number and comment. The default lookback is 2160 broker-server hours (90 days), capped at the latest 500 deals.
- Closed candles for M1, M5, M15, M30, H1, H4, D1 and W1.
- HMAC-SHA256 signed heartbeats, with timestamp and one-use nonce, signed by the local Windows agent and sent to KITT's existing `/live-api/profiles/{profile_id}/bridge/heartbeat` route.

It deliberately does not send broker passwords or investor passwords. Log in
inside MT5 first; the EA reads the authenticated terminal session. The order
Demo execution requires `EnableDemoOrderExecution=true`, an MT5 Demo account
whose server name contains `demo` or `trial`, and exact broker, login, server and
terminal identity matches. Real-account order execution is blocked in both the
backend and EA. Legacy Live switches are retained for compatibility but have no
execution effect.
The EA and local signer discover the broker, account login and server from MT5; KITT still enforces the server-side profile/account binding.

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
   For the current local setup, add `http://127.0.0.1:8000` (KITT API) and the signer URL assigned to this profile (8765 for the default Demo Live profile; 8766 for the Real Live profile). For a remote KITT deployment, add the HTTPS API origin as well.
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
- `EnableDemoOrderExecution`: `false` by default. Enable only for a deliberate, supervised Demo execution test after telemetry validation.
- `EnableLiveOrderExecution`: legacy compatibility input; ignored by the execution gate.
- `ExecutionPollSeconds`: 2 (allowed range 1–120 seconds).
- `MaxExecutionSlippagePoints`: 20 (allowed range 0–100).
- `KittMagicNumber`: `6121101` (positive identifier used to tag KITT orders).
- `CandleHistoryBars`: 300.
- `DealHistoryLookbackHours`: 2160 (90-day bootstrap; allowed range 1–2160 hours).

The EA rejects disconnected or unsupported broker accounts, unsafe timing values, and non-HTTPS remote API URLs. The local signer validates the active MT5 identity and signs only allowlisted bridge routes.

## Separate Demo Live and Real Live terminal bindings

KITT persists broker identity, authenticated heartbeat, positions, deal history and execution ownership by profile. The local signer must also be isolated per MT5 terminal. The signer now accepts an explicit profile, loopback port and terminal executable path, and verifies the SHA-256 terminal-data-path fingerprint reported by the EA on discovery, heartbeat and execution requests.

- **Demo Live:** use profile ID `default`, signer port `8765`, and the MT5 Demo terminal executable. Keep `EnableDemoOrderExecution=false` until the supervised Demo execution test is explicitly approved.
- **Real Live:** use profile ID `real-live`, signer port `8766`, and a separate MT5 terminal installation/data folder logged into the intended REAL account. Keep all execution inputs false. The signer itself refuses to sign execution routes from a REAL account, and the backend remains monitoring-only.

Example PowerShell commands (replace the second terminal path with the actual separate installation):

```powershell
# Demo Live terminal
.\bridge_agent\start-kitt-local.ps1 -ProfileId default -SignerPort 8765 -TerminalPath "C:\Program Files\MetaTrader 5\terminal64.exe"

# Real Live terminal — separate installation and data folder
.\bridge_agent\start-kitt-local.ps1 -ProfileId real-live -SignerPort 8766 -TerminalPath "D:\MT5-Real\terminal64.exe"
```

Run the launcher once for each profile. It reuses the same local KITT API and starts/reuses a distinct signer on each loopback port. In each terminal's EA inputs, set `ProfileId` to the matching profile and `AgentBaseUrl` to its signer URL. Do not point both signers at the same MT5 terminal executable/data folder: each profile must have its own terminal fingerprint and its own authenticated account. The backend pins the discovered account mode to the profile and rejects a later DEMO/REAL mode mismatch.

A profile is not considered connected merely because its signer starts. It becomes paired only after the EA sends signed discovery from the selected terminal, and its account identity is verified against that profile's persisted binding.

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

## Shared signal delivery and Demo execution command API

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
binding. The same account-bound signal delivery contract may provide read-only signals to authenticated MT5 accounts. Receiving or acknowledging a signal never authorizes an order. The order-command gate is Demo-only; Real accounts cannot poll, acknowledge or execute broker order commands.
This does not grant either terminal permission to trade: order commands have
a separate environment-specific execution gate. Backend Live Quick and Live Long permissions remain separate; local EA execution signing is currently Demo-only during this integration phase.

Signal publication is an internal operation, not a public HTTP endpoint. The
publisher requires an explicit upstream risk-approval flag and approval
reference, a non-expired setup, a valid stop-loss side, and the matching
`mt5_ea:{broker}:{account_id}` market-data source. Duplicate publication for
the same profile/setup returns the original signal. This is a delivery
contract only: receiving or acknowledging a signal does not authorize or
submit a broker order.

The EA polls an approved signal after a successful heartbeat, validates account identity, instrument, direction, risk approval, stop geometry and expiry, then sends a signed `RECEIVED` or `REJECTED` acknowledgement. Signal delivery is read-only. After a Demo signal is acknowledged, a separate command queue may deliver risk-sized commands. Real accounts cannot poll or receive execution commands.

## MT5 execution channel (Demo only)

The EA includes `KITT_DemoExecution.mqh`, which polls the authenticated
`/bridge/execution/poll` endpoint separately from signal delivery and telemetry.
Each command is leased to a terminal-instance ID derived by SHA-256 from the local terminal data path; another MT5 terminal instance cannot claim or acknowledge that command.
The server creates commands only after the approved signal has been received,
rechecks the setup and quote, sizes volume from a 0.25% equity risk budget using
broker tick-value-loss, tick size, volume step and margin metadata, and sends
commands only to a matching fresh Demo/Trial account. The Demo risk budget is capped
at 0.50%; if broker minimum volume would exceed the budget, no command is sent.
Real-account command polling is rejected server-side.

Before `OrderSend`, the EA independently checks the expected account mode, terminal and
account trade permissions, exact account/server identity, command expiry,
entry-price drift, symbol trade mode, volume constraints, current broker
loss-tick value against the approved cash-risk ceiling, SL/TP stop geometry,
free margin and MT5 `OrderCheck`. Netting/exchange accounts are prevented from
opening another position on a symbol that already has an open position. It writes a persistent terminal global-variable
marker before `OrderSend`; uncertain outcomes are reported as `UNKNOWN` and are
not automatically retried. This prevents duplicate submission after a lost
response, but uncertain cases require broker reconciliation.

`EnableDemoOrderExecution` is **false by default**. Demo entries require the actual MT5 Demo account mode, a Demo/Trial server, exact broker/login/server/terminal checks, fresh telemetry, valid risk sizing and the backend's active strategy/session gates. The legacy `EnableLiveOrderExecution` and `EnableLiveLongExecution` inputs are ignored. No setting or permission can enable Real-account order execution. MODIFY/CLOSE commands are Demo-only.

## Quick and Long Trading command compatibility

The same MQL5 execution transport supports both BUY and SELL market orders and preserves distinct backend ownership prefixes:
- `KQ` identifies a Quick Trading session position.
- `KL` identifies an unattended Long Trading position.

Both prefixes are extended with a command-specific suffix before submission, then preserved on broker-side close requests so MT5 history can be reconciled to the correct strategy owner. The generic command poll and position manager do not impose a Quick-only strategy rule.

Long Trading uses the same Demo-only MT5 signal and execution transport. When the profile's Long runtime is active, the candle-sync publisher assigns newly approved signals to the LONG owner; otherwise it preserves the QUICK owner. The Long scheduler queues only acknowledged LONG signals, using a persistent account-bound magic number/comment identity and independent position and aggregate-risk limits. Heartbeats reconcile Long-owned positions and deal history into the Long position ledger. Long position management is restricted to the verified Demo account. Enabling the EA alone does not activate broker Long Trading.

## Validation boundary

Automated CI checks the Python command lifecycle and static MQL5 contracts, but
cannot compile MQL5 or prove broker execution. MetaEditor compilation and
controlled MT5 Demo tests remain mandatory before enabling the EA input.

The MQL5 source must be compiled in MetaEditor and its signed heartbeat verified
against a local KITT instance as the sole MT5 terminal connector.
This repository's automated CI cannot compile an MQL5 Expert Advisor; a
successful Python test suite is not evidence that MetaEditor compilation or
broker-terminal integration has passed.


## Demo position management

The authenticated `/bridge/positions/manage` endpoint queues `MODIFY` or `CLOSE` commands only against an open KITT-managed position on the verified Demo account. `MODIFY` requires a tighter stop-loss and preserves the existing take-profit unless a valid replacement is supplied. `CLOSE` supports partial or full volume subject to the broker minimum and volume step. The EA rechecks the position ticket, KITT magic number/comment, direction, fresh quote, stop geometry, close volume and broker `OrderCheck` before sending the request. Commands are write-ahead marked to prevent blind retries. Uncertain stop modifications are reconciled against the next position snapshot; uncertain closes are reconciled against MT5 deal history. Real accounts cannot poll or acknowledge execution commands, including protective management commands. They remain telemetry-only.


## Quick broker-session lifecycle

Broker-bound Quick sessions use the existing BROKER_MONITOR_ONLY session mode for authenticated account binding, P/L reconciliation and session-scoped Demo entries. The scheduler now processes these sessions every five seconds: it calculates realised plus floating P/L after commissions, fees and swaps, transitions the session to CLOSING at its profit target or 30-minute deadline, and queues full-close commands only for positions matching that session's exact MT5 magic number and comment tag. Close commands preserve the session magic and append a short command identifier to the session comment so the resulting deal can be reconciled into the correct session P/L. Duplicate outstanding close commands are not re-issued. A session is marked complete only after a fresh broker snapshot confirms that no session-owned positions remain.

The local API also exposes POST /quick-api/sessions/{session_id}/process for an immediate reconciliation/management cycle. This process endpoint reconciles session state and runs the same safe entry/management cycle as the scheduler. The scheduler automatically queues a session-owned entry from an acknowledged, unexpired KITT signal while the session remains RUNNING; the `POST /quick-api/sessions/{session_id}/execute-signal` endpoint is also available for an explicit immediate cycle. Quick broker sessions are Demo-only. Target/deadline handling stops new entries and queues closes only for the session's exact magic/comment identity. Real-account order submission and management remain blocked.

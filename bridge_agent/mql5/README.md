# KITT MQL5 Telemetry Bridge

This Expert Advisor sends authenticated, read-only MT5 telemetry directly from
the MetaTrader 5 terminal to KITT. It is an alternative transport to the
Windows Python MT5 telemetry agent. It does not submit, modify, or close trades.

## What it sends

- Account login/server identity and terminal connectivity.
- Account currency, balance, equity, used margin, free margin and leverage, only when the configured account identity matches.
- Bid/ask snapshots, account leverage, and broker-provided symbol specifications for EURUSD and XAUUSD, including contract size, profit/loss tick values, volume bounds/step and profit/margin currencies. Directional margin per lot is calculated by MT5's non-executing `OrderCalcMargin` function for both BUY and SELL.
- Read-only open-position snapshots for those two instruments, including ticket/position identity, direction, volume, open/current price, floating profit, swap, stop/target, magic number and comment.
- Recent trade-deal history for those two instruments, including position identity, entry/exit classification, profit, commission, swap, fee, magic number and comment. The default lookback is two broker-server hours, capped at the latest 500 deals.
- Closed candles for M1, M5, M15, M30, H1, H4, D1 and W1.
- HMAC-SHA256 signed heartbeats, with timestamp and one-use nonce, compatible
  with KITT's existing `/live-api/profiles/{profile_id}/bridge/heartbeat` route.

It deliberately does not send broker passwords or investor passwords. Log in
inside MT5 first; the EA reads the authenticated terminal session.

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
   For the current local setup, add `http://127.0.0.1:8000`. For a remote
   deployment, add the HTTPS origin only.
6. Attach the EA to one chart. It can report both canonical symbols; the chart
   symbol does not change the two-instrument scope.

## Inputs for the current local Headway-Demo setup

- `ApiBaseUrl`: `http://127.0.0.1:8000`
- `ProfileId`: `default`
- `SharedSecret`: the same high-entropy value as KITT's
  `LIVE_BRIDGE_SHARED_SECRET` (never commit or share it).
- `BrokerCode`: `HEADWAY`
- `ExpectedAccountLogin`: the exact numeric login shown in MT5.
- `ExpectedServerName`: the exact server label shown in MT5, e.g.
  `Headway-Demo`.
- `EurUsdSymbol` and `XauUsdSymbol`: exact Market Watch symbols. Defaults
  are `EURUSD` and `XAUUSD`.
- Broker-server UTC offset is detected dynamically from MT5 server time and UTC. The EA stops sending telemetry if it cannot determine a plausible offset.
- `HeartbeatSeconds`: 15 (telemetry cadence; independent of signal polling).
- `CandleSyncSeconds`: 60.
- `SignalPollSeconds`: 2 (allowed range 1–120 seconds). A one-second EA scheduler keeps signal polling independent from the slower telemetry heartbeat.
- `CandleHistoryBars`: 300.
- `DealHistoryLookbackHours`: 2 (allowed range 1–24 hours).

The EA rejects an empty/short secret, unsupported broker code, missing expected
account/server, unsafe timing values, and non-HTTPS remote URLs.

## Remote connectivity model

The EA initiates outbound HTTPS requests from the MT5 terminal to KITT. No
inbound port needs to be opened on the PC, and the broker terminal does not
need to accept public internet connections.

- **Current low-cost stage:** run the KITT API on the Windows PC and use
  `http://127.0.0.1:8000`. The PC and MT5 terminal must remain on.
- **Later cloud stage:** deploy KITT's persistent Python API/worker on a
  secured host, configure a dedicated HTTPS URL, and point the EA at that URL.
  The EA can then relay telemetry while the terminal is running on a Windows
  VPS or another always-on Windows machine.
- Supabase may later store user identity, configuration, history and dashboard
  state; it does not replace the persistent Python research worker or MT5
  terminal.

Do not expose a local HTTP API to the public internet. Use HTTPS for remote
connectivity, a unique secret per profile/installation, firewall restrictions,
and secret rotation after any suspected disclosure.

## Signal delivery API (server side implemented; EA polling pending)

The API now exposes two additional signed POST routes:

- `/live-api/profiles/{profile_id}/bridge/signals/poll` with JSON
  `{"limit":10}`. The limit is 1–20. The response contains account-scoped
  signals and a delivery count. A delivered signal is returned again until it
  is acknowledged, so a transient lost response does not silently lose it.
- `/live-api/profiles/{profile_id}/bridge/signals/ack` with JSON
  `{"signal_id":"...","outcome":"RECEIVED","reason":""}`. Outcomes are
  `RECEIVED` or `REJECTED`; acknowledgements are idempotent and scoped to
  the same profile.

Both routes use the existing timestamp, one-use nonce and HMAC-SHA256 request
signature headers. The signature canonical string includes the exact HTTP
method, URL path and raw JSON request body. The API refuses polling and
acknowledgement unless the profile has a fresh authenticated MT5 connection
whose broker, account and configured server identity match its selected
binding. The same approved signal pipeline serves Demo and Live accounts.
This does not grant either terminal permission to trade: order commands have
a separate environment-specific execution gate, and Live order submission
remains disabled until Demo validation is complete.

Signal publication is an internal operation, not a public HTTP endpoint. The
publisher requires an explicit upstream risk-approval flag and approval
reference, a non-expired setup, a valid stop-loss side, and the matching
`mt5_ea:{broker}:{account_id}` market-data source. Duplicate publication for
the same profile/setup returns the original signal. This is a delivery
contract only: receiving or acknowledging a signal does not authorize or
submit a broker order.

The EA now polls one signal after a successful heartbeat, parses the required fields, verifies broker/account identity, symbol allowlist, direction, KITT risk-approval flag, entry/stop geometry and expiry, then sends a signed `RECEIVED` or `REJECTED` acknowledgement. Demo and Live terminals use this same signal contract. A valid acknowledgement means only that the terminal received the signal; it does not authorize an order. If acknowledgement fails, the signal remains available for retry. The current EA is still read-only and never sends an order request.

## Important execution boundary

This EA is **telemetry-only**. It has no order-send, order-modify, or
position-close implementation. KITT's live order endpoint remains blocked and
the Quick Trading session screen remains monitoring-only.

The MQL5 source must be compiled in MetaEditor and its signed heartbeat verified
against a local KITT instance before replacing the existing Python bridge.
This repository's automated CI cannot compile an MQL5 Expert Advisor; a
successful Python test suite is not evidence that MetaEditor compilation or
broker-terminal integration has passed.

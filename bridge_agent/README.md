# KITT MT5 bridge

## Windows setup

1. Keep `LIVE_BRIDGE_SHARED_SECRET` in the KITT root `.env`. Do not enter it in MT5.
2. Install the signer dependency from the KITT root:
   `\.venv\Scripts\python.exe -m pip install -r bridge_agent\python\requirements.txt`
3. Start the signer in its own PowerShell window:
   `\.venv\Scripts\python.exe bridge_agent\python\kitt_local_signer.py`
4. In MT5, open **Tools → Options → Expert Advisors** and allow WebRequest URLs:
   - `http://127.0.0.1:8000` (KITT API)
   - `http://127.0.0.1:8765` (local signer)
5. Compile and attach `KITT_Telemetry_Bridge.mq5`. Inputs no longer ask for a shared secret, broker code, account login, or server name; these are discovered from the connected MT5 terminal.
6. Keep the unified `EnableBrokerOrderExecution` switch OFF for telemetry and validation. Legacy mode-specific switches do not authorize entries.

The signer binds only to `127.0.0.1:8765`, independently reads the active account through the MetaTrader5 Python package, recognizes Headway/Exness, verifies broker/account/server/terminal identity and signs allowlisted execution requests for MT5 DEMO or REAL accounts. Contest and unknown account modes are rejected. KITT has one broker-connected LIVE workspace; MT5-reported DEMO/REAL mode does not create separate workspaces or execution paths. The EA obtains the HMAC signature from the signer and sends the signed request to the KITT API (normally `http://127.0.0.1:8000`).

Run signer unit tests with:
`\.venv\Scripts\python.exe -m unittest discover -s bridge_agent\python -p test_local_signer.py -v`

**Security boundary:** the backend HMAC secret is not embedded in the EA. The signer is loopback-only and route-restricted, but another process running as the same Windows user can call a loopback service. Do not expose port 8765 to the network.


## Automatic local startup (Windows)

From the KITT repository root, run:

`powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\bridge_agent\start-kitt-local.ps1`

The launcher checks the active MT5 terminal through the repository virtual environment, reuses a healthy KITT API already listening on loopback, starts the API only when it is absent, and starts the local signer only when it is absent. It does not terminate unknown processes or expose either service beyond localhost. Logs are written to `logs\local-bridge`.

Run this launcher after signing in to Windows/MT5. Attach the EA to one EURUSD or XAUUSD chart once and save the MT5 profile/template; MT5 can then restore the chart and EA on subsequent terminal starts. The launcher cannot silently attach an EA to a chart because the MetaTrader5 Python API does not provide a supported chart-EA attachment operation. The EA's unified `EnableBrokerOrderExecution` switch must remain OFF during telemetry validation.


## Market Director session telemetry

The current EA sends a separate authenticated `market_sessions` heartbeat array for EURUSD and XAUUSD. It is built from MT5 `SymbolInfoSessionTrade`, broker server time and `SYMBOL_TRADE_MODE`; it does not depend on `SymbolInfoTick`, so the recurring broker schedule remains observable during daily breaks and weekends when no quote is arriving. Symbol-level disabled and close-only modes are kept separate from the session clock, and long-only/short-only restrictions are checked against each proposed direction.

KITT keeps session state separate from quote, candle, account and position evidence:

- `OPEN`: broker session schedule reports open.
- `DAILY_BREAK`: broker schedule reports a weekday interval outside trading hours.
- `WEEKEND_CLOSED`: broker schedule and the FX weekly baseline identify weekend closure.
- `PRE_CLOSE` / `REOPENING`: conservative entry buffers.
- `DISCONNECTED` / `UNKNOWN`: no trusted market-state claim; new entries fail closed.

A recurring MT5 weekly session schedule is not a date-specific holiday calendar. KITT does not invent holiday certainty from a missing tick. If the broker does not provide a trustworthy session snapshot, the state is UNKNOWN and new entries remain blocked. Broker entry delivery uses the same authenticated execution path for MT5 DEMO and REAL accounts. CONTEST and UNKNOWN account modes fail closed. Account mode is telemetry, not a workspace or separate permission path. Fresh quotes, account/position reconciliation, current account-bound M1 candles and fresh recovery evidence are required before Quick or Long entry delivery resumes.

Closed-session quote/candle silence is normal: it is not recorded as a feed failure merely because no new tick or candle arrived. Existing broker positions remain tracked and owned; disconnection or missing telemetry is never treated as proof that a position closed.

After updating the EA, compile the current `KITT_Telemetry_Bridge.mq5` in MetaEditor and replace the installed EA files in the MT5 Experts\KITT folder. Keep the unified `EnableBrokerOrderExecution` switch OFF. The EA's local compile is a required verification step because GitHub CI cannot compile MetaTrader MQL5 binaries.

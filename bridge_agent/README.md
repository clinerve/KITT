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
6. Keep all three execution switches disabled for the first telemetry test.

The signer binds only to `127.0.0.1:8765`, independently reads the active account through the MetaTrader5 Python package, recognizes Headway/Exness, verifies heartbeat identity, and refuses to sign execution requests unless the active MT5 account is Demo. The EA obtains the HMAC signature from the signer and sends the signed request to the KITT API (normally `http://127.0.0.1:8000`).

Run signer unit tests with:
`\.venv\Scripts\python.exe -m unittest discover -s bridge_agent\python -p test_local_signer.py -v`

**Security boundary:** the backend HMAC secret is not embedded in the EA. The signer is loopback-only and route-restricted, but another process running as the same Windows user can call a loopback service. Do not expose port 8765 to the network.


## Automatic local startup (Windows)

From the KITT repository root, run:

`powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\bridge_agent\start-kitt-local.ps1`

The launcher checks the active MT5 terminal through the repository virtual environment, reuses a healthy KITT API already listening on loopback, starts the API only when it is absent, and starts the local signer only when it is absent. It does not terminate unknown processes or expose either service beyond localhost. Logs are written to `logs\local-bridge`.

Run this launcher after signing in to Windows/MT5. Attach the EA to one EURUSD or XAUUSD chart once and save the MT5 profile/template; MT5 can then restore the chart and EA on subsequent terminal starts. The launcher cannot silently attach an EA to a chart because the MetaTrader5 Python API does not provide a supported chart-EA attachment operation. All EA broker-order switches must remain disabled during telemetry validation.

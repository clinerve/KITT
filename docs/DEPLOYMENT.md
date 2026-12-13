# KITT supervised deployment

The research scheduler is an in-process worker started by the FastAPI application. For unattended operation, run KITT on an always-on host under a process supervisor. A browser tab or a sleeping development Codespace is not an always-on host.

## systemd example

1. Create a dedicated Linux service account named `kitt`.
2. Place the repository at `/opt/kitt`, create its virtual environment at `/opt/kitt/.venv`, and install `requirements.txt`.
3. Create `/etc/kitt/kitt.env` with permissions restricted to the service account. Configure the dashboard login before starting KITT:
   - Set `DASHBOARD_USERNAME` to the operator login.
   - Set `DASHBOARD_PASSWORD` to a unique password of at least 14 characters.
   - Set `DASHBOARD_SESSION_SECRET` to a separately generated random value of at least 32 characters. Do not reuse the MT5 bridge shared secret.
   - Keep `LIVE_BRIDGE_SHARED_SECRET` separate; it authenticates the MT5 EA and is not a dashboard login.
   - Do not commit any of these values or share them in chat.
   
   Generate independent random values with `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Store the output privately in the server environment.
4. Review `deploy/kitt.service.example`. Adjust paths and account names if your host differs, then install it as `/etc/systemd/system/kitt.service`.
5. Reload systemd and enable the service at boot:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now kitt
sudo systemctl status kitt
```

6. Sign in to the dashboard, then verify `/runtime-api/health`, `/scheduler-api/worker`, and the configured schedule list. These diagnostic API routes require the same authenticated session. Configure the required symbol/timeframe schedules in the dashboard's Market Analysis workspace.

## Dashboard authentication and remote access

- The dashboard is closed by default until `DASHBOARD_USERNAME`, `DASHBOARD_PASSWORD` (14+ characters), and `DASHBOARD_SESSION_SECRET` (32+ characters) are configured. Unconfigured authentication returns a setup error rather than silently allowing anonymous access.
- Browser sessions use a signed, expiring, HttpOnly, SameSite=Strict cookie and a per-session CSRF token for state-changing requests. The login password is independent of MT5 broker credentials.
- All dashboard APIs and dashboard assets require an authenticated session. The MT5 EA's discovery, heartbeat, signal and execution transport endpoints are exempt from browser cookies only because each independently verifies the bridge HMAC signature and replay nonce.
- The example service binds Uvicorn to `127.0.0.1`; keep that loopback binding. Remote phone access must use HTTPS through a properly configured reverse proxy that forwards the original scheme. Configure Uvicorn proxy-header trust only for the actual reverse proxy. Do not bind the signer to a public interface or expose an unauthenticated API port to the internet.
- The dashboard login is single-operator environment configuration, not a multi-user account-management system. Rotate the password and session signing secret if the host or browser session is suspected compromised.

## Operational constraints

- The example intentionally runs one Uvicorn worker. The schedule worker is process-local; multiple API workers would create multiple polling threads. SQLite schedule claims reduce duplicate cycles, but one supervised process is the supported deployment baseline.
- systemd restarts the process after an unexpected exit and starts it after host reboot. It cannot protect against host power loss, network outages, provider outages, or an unavailable VPS.
- Schedules and their last-run timestamps persist in SQLite. After restart, the worker resumes polling and runs schedules when their persisted intervals are due.
- The host must have persistent storage for `storage/kitt.db`; back it up using a consistent SQLite-aware backup procedure.
- Market closures and stale, malformed or future-dated candles are handled as unavailable/closed states. KITT must never synthesize candles to keep a cycle running.
- The service runs research and setup monitoring only. Demo simulation remains virtual. LIVE remains disconnected and no broker order execution is available.
- Place the API behind a properly configured TLS reverse proxy and restrict access to administrative endpoints before exposing it publicly.

This is a deployment template, not a guarantee of uninterrupted service. Monitor service health and provider availability.

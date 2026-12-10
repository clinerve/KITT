# KITT supervised deployment

The research scheduler is an in-process worker started by the FastAPI application. For unattended operation, run KITT on an always-on host under a process supervisor. A browser tab or a sleeping development Codespace is not an always-on host.

## systemd example

1. Create a dedicated Linux service account named `kitt`.
2. Place the repository at `/opt/kitt`, create its virtual environment at `/opt/kitt/.venv`, and install `requirements.txt`.
3. Create `/etc/kitt/kitt.env` with permissions restricted to the service account. Add only the market-data provider configuration required by your deployment. Do not commit API tokens or credentials.
4. Review `deploy/kitt.service.example`. Adjust paths and account names if your host differs, then install it as `/etc/systemd/system/kitt.service`.
5. Reload systemd and enable the service at boot:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now kitt
sudo systemctl status kitt
```

6. Verify `/runtime-api/health`, `/scheduler-api/worker`, and the configured schedule list. Configure the required symbol/timeframe schedules in the dashboard's Market Analysis workspace.

## Operational constraints

- The example intentionally runs one Uvicorn worker. The schedule worker is process-local; multiple API workers would create multiple polling threads. SQLite schedule claims reduce duplicate cycles, but one supervised process is the supported deployment baseline.
- systemd restarts the process after an unexpected exit and starts it after host reboot. It cannot protect against host power loss, network outages, provider outages, or an unavailable VPS.
- Schedules and their last-run timestamps persist in SQLite. After restart, the worker resumes polling and runs schedules when their persisted intervals are due.
- The host must have persistent storage for `storage/kitt.db`; back it up using a consistent SQLite-aware backup procedure.
- Market closures and stale, malformed or future-dated candles are handled as unavailable/closed states. KITT must never synthesize candles to keep a cycle running.
- The service runs research and setup monitoring only. Demo simulation remains virtual. LIVE remains disconnected and no broker order execution is available.
- Place the API behind a properly configured TLS reverse proxy and restrict access to administrative endpoints before exposing it publicly.

This is a deployment template, not a guarantee of uninterrupted service. Monitor service health and provider availability.

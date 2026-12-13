# KITT

> **Active development branch:** `batch-11-integration`. All ongoing KITT implementation, integration, fixes, and validation commits belong on this branch. Do not develop new KITT features on the divergent `main` line. The established repository architecture and completion roadmap in `docs/KITT_COMPLETION_ROADMAP.md` remain the source of truth.


KITT is an independent market-intelligence, historical-research and virtual paper-simulation workspace built with FastAPI, SQLite and a responsive browser dashboard.

**Operating architecture:** KITT has isolated DEMO and LIVE environments. DEMO includes an internal SQLite virtual ledger. LIVE is a selectable capability, not proof of a connected broker or permission to trade. The authenticated MT5 Expert Advisor bridge, account-bound telemetry, candle synchronization, signal delivery and guarded execution-command transport are implemented in the integration branch. A fresh authenticated terminal, exact broker/account/server binding, verified current market data, complete reconciliation and explicit environment-specific permissions are still required. Broker order execution remains disabled by default; never treat a successful API health check or EA compile as proof of broker readiness.

## Quick start

Python 3.12+ is recommended.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Before starting the server, edit `.env` and set:
- `DASHBOARD_USERNAME` to your KITT operator username.
- `DASHBOARD_PASSWORD` to a unique password of at least 14 characters.
- `DASHBOARD_SESSION_SECRET` to an independent random secret of at least 32 characters. Generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
- Keep `DASHBOARD_SESSION_SECRET` separate from `LIVE_BRIDGE_SHARED_SECRET`; never use your MT5 broker password as the dashboard password.

Then start KITT:

```bash
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Open `/dashboard/v2` and sign in with the dashboard credentials. `/login` is the sign-in page, `/docs` and `/runtime-api/health` are protected by the same dashboard session. Only the minimal `/status` and `/health` probes are public. Remote phone access must use HTTPS through a trusted reverse proxy; do not expose the development server or local MT5 signer directly to the public internet..

On Windows, activate the environment with `.venv\\Scripts\\activate`.

## Market data configuration

KITT does not ship fabricated market prices or a preconfigured external market-data vendor. The authenticated MT5 EA can supply broker candles when its account identity and telemetry are verified. An optional trusted HTTPS JSON candle endpoint can also be configured in `.env`:

- `KITT_MARKET_DATA_URL`: HTTPS endpoint. KITT appends `symbol`, `timeframe` and `limit` query parameters.
- `KITT_MARKET_DATA_TOKEN`: optional bearer token.
- `KITT_MARKET_DATA_TIMEOUT`: request timeout in seconds (3–60).
- `KITT_MARKET_DATA_CANDLES_PATH`: dot-separated response path, default `candles`.
- `KITT_FIELD_TIMESTAMP`, `KITT_FIELD_OPEN`, `KITT_FIELD_HIGH`, `KITT_FIELD_LOW`, `KITT_FIELD_CLOSE`, `KITT_FIELD_VOLUME`: optional provider field mapping.

Expected response shape:

```json
{
  "candles": [
    {
      "timestamp": "2026-01-01T00:00:00Z",
      "open": 1.0,
      "high": 1.1,
      "low": 0.9,
      "close": 1.05,
      "volume": 100
    }
  ]
}
```

The values above illustrate the schema only; they are not market data. KITT validates and normalizes returned candles before importing them. A configured endpoint is not considered healthy until an ingestion succeeds. CSV import is also available through the API.

## Research setup quality and daily target

The daily target is three qualifying research setups, not a production quota. KITT only publishes a candidate when its rule score reaches 75/100 and the latest close confirms a break beyond the previous candle's high or low. If fewer than three candidates qualify, the dashboard reports the shortfall and KITT does not lower the threshold to fill it. The target is measured in UTC.

## Virtual demo setup dispatch

When **Autonomous Demo** permission is enabled, the control API can dispatch a batch of currently pending research setups to the virtual demo queue:

- `POST /control-api/demo-queue/dispatch-pending`
- JSON body: `{"quantity": 0.01, "leverage": 1, "limit": 20}` (an optional `account_id` can select the active demo account).
- Every setup is checked independently; the queue enforces finite positive values, correct stop/target geometry, demo risk limits and duplicate-setup protection.
- A successfully simulated setup transitions to `ACTIVE`; rejected or duplicate requests are reported separately.
- A rejected setup attempt remains in the audit queue. An explicit retry is available at `POST /control-api/demo-queue/from-setup/{setup_id}/retry`; it creates a new numbered attempt and never overwrites the rejected record. Only a latest `REJECTED` attempt can be retried.
- Scheduled research cycles re-check active/pending setup validity only against fresh, timestamp-validated candles. A setup whose stop reference is crossed is terminally invalidated and recorded in lifecycle history; the cycle then searches for a fresh qualifying setup. Stale, malformed, future-dated or missing data never invalidates a setup or creates a replacement. During the standard New York FX weekend closure, stale data is reported as `market_closed` rather than treated as a feed failure.
- A persistent in-process schedule worker starts with the API, polls enabled schedules every 15 seconds, and exposes health at `GET /scheduler-api/worker`. The Market Analysis workspace includes controls for enabling/disabling per-symbol/timeframe schedules and inspecting worker health. It runs scheduled research/setup monitoring and checks open virtual demo positions against fresh stored M1 candle closes. It does not use stale/closed-market data, and it cannot submit broker orders. The host still needs a process supervisor/restart policy for genuine 24/7 availability. A persistent, account-scoped demo sizing profile is available in Trading Zone. When enabled, it supplies quantity and leverage to setup dispatch, caps setups considered per cycle, and enforces a concurrent virtual-position ceiling. Direct queue requests that conflict with the enabled profile are rejected. The concurrent-position ceiling is rechecked inside a serialized SQLite write transaction, preventing simultaneous requests from exceeding the configured cap. The central demo risk gate still applies; the profile does not enable unattended dispatch. Unattended demo dispatch remains disabled until its complete lifecycle and recovery tests are accepted.

DEMO dispatch remains virtual and uses the internal demo ledger. `GET /control-api/environments` describes the environment contract. The LIVE bridge is present but reports disconnected/not-ready until a matching MT5 terminal is authenticated and account-bound, market data is fresh, broker state is reconciled, and all independent risk and execution gates pass. DEMO and LIVE account state remain isolated.

## Always-on deployment

See [the supervised deployment guide](docs/DEPLOYMENT.md) and the systemd service template at `deploy/kitt.service.example`. Use an always-on host with persistent storage and a process supervisor; development workspaces may sleep or stop.

## Main workspaces

- **Overview:** backend-reported readiness, provider configuration, virtual account state and operating permission.
- **Market Monitor:** one symbol/timeframe view, populated only from verified data.
- **Free Setups:** generated research setups and lifecycle records.
- **Market Analysis:** trend, structure, indicators, volatility and multi-timeframe analysis.
- **Trading Zone:** virtual account, simulated positions, pending simulation requests, ledger and risk controls.
- **Learning & Performance:** recorded outcomes, backtests, walk-forward evaluation, experiments and feedback.
- **Diagnostics:** runtime component checks, research-worker state and recorded activity.

Supported instruments: EURUSD and XAUUSD. Supported timeframes: M1, M5, M15, M30, H1, H4, D1 and W1.

## Validation

```bash
python -m compileall -q app tests
python -m pytest -q
for file in app/static/v2/js/*.js; do node --check "$file"; done
git diff --check
```

## Safety and data integrity

- Demo balances, fills, positions, leverage and P&L are virtual simulation values only.
- LIVE capability selection does not imply broker connectivity or execution readiness. Keep all EA execution inputs false during integration and validation.
- Market feed health must be established by fresh, authenticated ingestion for the intended broker account; stale or rejected candles must remain visible as warnings/failures.
- Missing data is represented as unavailable; KITT must not invent candles, prices, volume, spread or account values.
- Backtest and strategy results are research observations, not promises of future performance.

For secure phone access to a Windows-hosted KITT instance, see [Private Windows-to-phone dashboard access](docs/REMOTE_ACCESS_WINDOWS.md).

See [KITT completion roadmap](docs/KITT_COMPLETION_ROADMAP.md) for the seven-milestone status and release acceptance criteria.

# KITT MT5 Bridge Agent (telemetry-only)

## Alternative: native MQL5 telemetry bridge

A read-only Expert Advisor is available at
[`mql5/KITT_Telemetry_Bridge.mq5`](mql5/KITT_Telemetry_Bridge.mq5), with
setup instructions in [`mql5/README.md`](mql5/README.md). It sends the same
authenticated heartbeat format directly from the MT5 terminal. It is not yet
compiled or validated in MetaEditor; keep the existing Python bridge available
until the EA is compiled and its telemetry is verified locally.


## MT5 broker-server timestamp offset

MT5 chart and history timestamps use broker-server time. KITT's freshness checks
and candle database use UTC. If the broker's server is UTC+2, configure the
bridge with `KITT_MT5_SERVER_UTC_OFFSET_HOURS=2`; the bridge subtracts two hours
from both tick timestamps and historical candle timestamps before sending them.
The bridge heartbeat signature timestamp remains the PC's UTC epoch and is not
modified.

For the currently connected Headway-Demo account, the observed tick timestamps
are two hours ahead of UTC, and Headway's published winter schedule identifies
GMT+2 terminal time. Set the offset explicitly in the PowerShell session before
starting the bridge:

```powershell
$env:KITT_MT5_SERVER_UTC_OFFSET_HOURS = "2"
```

The default is `0` (no conversion), so an unset value never silently guesses a
broker timezone. This setting is a fixed offset, not an automatic daylight-saving
rule. Reconfirm the Headway server offset when its seasonal clock changes; use
`3` if the server is confirmed to be UTC+3. Do not change the Windows timezone
to compensate for broker-server timestamps.


This agent runs beside a **Windows MetaTrader 5 desktop terminal** and reports
account identity and terminal health to KITT. It does not place, modify, or close
orders. KITT's LIVE order endpoint remains blocked.

## Requirements

- Windows 10/11, 64-bit Python 3.12, and the MetaTrader 5 desktop terminal.
- The terminal must already be logged in to the selected trading account.
- A reachable KITT API base URL. Use HTTPS for remote deployments.
- A random shared secret of at least 32 characters, configured as an environment
  variable in both KITT and this agent. Never commit the secret.

Install the official MetaTrader5 Python package in the Windows environment:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install MetaTrader5
```

## Environment

Set these variables in the local Windows shell (PowerShell example):

```powershell
$env:KITT_API_URL = "https://YOUR-KITT-HOST"
$env:KITT_PROFILE_ID = "default"
$env:KITT_BRIDGE_SHARED_SECRET = "YOUR-32-PLUS-CHARACTER-RANDOM-SECRET"
$env:KITT_BROKER = "HEADWAY"
$env:KITT_ACCOUNT_ID = "YOUR-MT5-LOGIN"
$env:KITT_SERVER_NAME = "EXACT-SERVER-NAME-SHOWN-IN-MT5"
# Optional if MT5 is not found automatically:
$env:MT5_TERMINAL_PATH = "C:\Program Files\MetaTrader 5\terminal64.exe"
```

For Exness, set `KITT_BROKER=EXNESS` and use the exact MT5 login and server
shown in the Exness Personal Area. For Headway, use the exact MT5 login and
server shown in Headway's account details. The profile's selected broker and
account ID must match these values.

Configure KITT's deployment secret as `LIVE_BRIDGE_SHARED_SECRET`. The agent
uses the same secret to sign each request with HMAC-SHA256, including the
timestamp, one-time nonce, HTTP method, endpoint path, and exact JSON body.
KITT rejects stale requests, invalid signatures, replayed nonces, and account
identity mismatches.

## Run

```powershell
python mt5_bridge.py --once
python mt5_bridge.py
```

A heartbeat is sent every 15 seconds. KITT marks the bridge stale after 90
seconds without a valid heartbeat. A successful heartbeat means only that
telemetry is paired and fresh; it does **not** enable trading.

## Security boundary

- Do not put broker passwords, investor passwords, or API keys in this agent's
  environment or in the KITT repository. Log into the terminal manually.
- Do not expose the MT5 terminal or this agent to the public internet.
- Use a unique high-entropy bridge secret and HTTPS for remote KITT hosts.
- This agent is telemetry-only. Broker order execution, idempotency, protective
  stop verification, risk enforcement, and reconciliation are not implemented
  by this component. Do not treat it as permission to trade LIVE.


## Broker symbol mapping and market telemetry

The agent reports read-only bid/ask ticks and the broker's actual symbol
specifications for the two canonical KITT instruments. It does not guess suffixes
or prefixes. If a broker account lists `EURUSD.raw`, set:

```powershell
$env:KITT_SYMBOL_EURUSD = "EURUSD.raw"
$env:KITT_SYMBOL_XAUUSD = "XAUUSD"
```

Use the exact names shown in that account's MT5 Market Watch. The defaults are
exactly `EURUSD` and `XAUUSD`; a missing symbol is reported as unavailable,
not silently mapped to a similar instrument.

KITT records bid, ask, tick timestamp, precision, point, tick size/value and
directional tick values, contract size, MT5-calculated BUY/SELL margin per lot,
profit/margin currencies, minimum/maximum/step volume, trade mode and Market
Watch visibility. The account heartbeat also carries currency, balance, equity,
used/free margin and leverage, plus read-only open-position and recent trade-deal
snapshots for EURUSD and XAUUSD. Position and deal snapshots include ticket and
position identifiers, direction/entry, P/L, swap, commission/fees, magic number
and comment so KITT can verify Quick Trading session ownership. If MT5 cannot
provide either snapshot, the agent refuses to send a misleading empty snapshot;
KITT will treat the bridge as stale and block reconciliation. Deal history is
limited to the most recent two hours by default and 500 rows; truncation is
explicit and blocks final P/L reconciliation. Optional lookback setting:

```powershell
$env:KITT_DEAL_HISTORY_LOOKBACK_HOURS = "2"
```

Quotes
older than 30 seconds are marked unusable for time-sensitive preflight. These
specifications are telemetry only: they do not approve an order or replace
independent risk, margin, stop-distance and execution checks.


## Historical candle synchronization

The bridge now synchronizes closed MT5 candles for both canonical instruments
across M1, M5, M15, M30, H1, H4, D1 and W1. It requests MT5 position 1 onward,
so the currently forming candle (position 0) is excluded. The default history
window is 300 bars per instrument/timeframe and syncs every 60 seconds.

Optional Windows environment settings:

```powershell
$env:KITT_CANDLE_HISTORY_BARS = "300"
$env:KITT_CANDLE_SYNC_INTERVAL_SECONDS = "60"
```

The heartbeat carries signed candle batches. KITT validates candle structure,
chronological ordering, OHLC integrity and future timestamps before importing
them into the existing `market_candles` dataset with source provenance
`mt5_bridge:<broker>:<account>`. Duplicate imports are handled by the existing
dataset upsert logic. Integrity warnings (for example, weekend gaps) remain
visible rather than being silently repaired.

This is historical closed-bar synchronization, not a tick stream. The existing
market dataset and research pipeline can consume these records; a separate
strategy/runtime wiring step is still required before any strategy can act on
the broker feed. LIVE order submission remains disabled.


## Source-isolated research scans

After the bridge has synchronized candles, request a research-only scan while
pinning it to the selected broker account's dataset:

```http
POST /feed-api/scan
Content-Type: application/json

{
  "symbol": "EURUSD",
  "timeframe": "H1",
  "limit": 500,
  "source": "mt5_bridge:exness:YOUR_ACCOUNT_ID"
}
```

Use `mt5_bridge:headway:YOUR_ACCOUNT_ID` for a Headway account. The source
string must match the KITT profile's selected broker and account. The scan
passes that source through primary candles, multi-timeframe context, research
cycles, price-action analysis and setup generation. Provider health is filtered
to the same account source.

If multiple data sources are present and no source is selected, KITT blocks
the scan rather than combining candles from different feeds. A completed scan
is research-only: it does not open, modify or close a broker position.


## Closed-candle scan deduplication

KITT's research-only scan endpoint is idempotent for each exact combination of
broker-account source, instrument, timeframe and latest explicitly closed candle.
Repeated requests for the same candle return `already_processed` with the
previous result instead of creating another research cycle or setup. A
concurrent request returns `scan_in_progress`. Failed scans may be retried;
a stale processing lease can be reclaimed after ten minutes.

The ledger is stored in KITT's SQLite database and can be inspected through:

```http
GET /feed-api/scan-history?symbol=EURUSD&timeframe=H1&source=mt5_bridge%3Aexness%3AYOUR_ACCOUNT_ID&limit=50
```

A new closed candle creates a new scan identity. A different broker account is
also a different identity, even when its candle timestamp matches. This is
research deduplication only; it does not authorize, submit or simulate a broker
order.


The signed bridge heartbeat also triggers the research-only scan for each
accepted candle batch once at least 100 closed candles exist for that exact
source, instrument and timeframe. The scan result is included under
`market_sync.results[].research_scan`. Until 100 candles are available, the
batch reports `awaiting_history`. Scan failures are reported separately and
do not undo a valid candle import or enable order execution.

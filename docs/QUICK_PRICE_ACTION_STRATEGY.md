# KITT Quick Intrabar Price-Action Strategy

**Status:** implementation in progress; broker order submission remains disabled during validation.

## Architecture boundary

Quick Trading is an independent calculated price-action execution engine. It does not consume Long Trading setups, Research setup lifecycle, retest candidates, supply/demand zones, or Long candle-validation decisions. Long Trading alone owns setup generation and validation.

Quick's decision inputs are:

- Live XAUUSD executable bid/ask and tick timestamp from the authenticated MT5 quote lane.
- M1 price movement, candle direction, current candle open and time remaining to close.
- M1 recent price structure and short-term momentum.
- M5 and M15 directional context.
- Equity, balance, free/used margin, broker contract specifications, current positions, pending exposure, profit objectives and realised/floating P/L.

A Quick action may occur inside an M1 candle. It does not wait for that candle to close when the live price-action rule has already triggered.

## Current strategy calculation

1. Read the latest closed M1, M5 and M15 candles for historical trend context.
2. Classify each timeframe's direction using EMA 5/13 and the latest completed close.
3. Read the current authenticated XAUUSD quote independently. This quote represents the forming M1 candle's current price; compare it with the previous M1 close and M1 fast trend to estimate the live candle direction.
4. Require M5 and M15 directional agreement. If the higher-timeframe direction conflicts or is sideways, return HOLD.
5. Require the current M1 intrabar direction to align with the M5/M15 bias.
6. Evaluate whether current executable price has crossed the recent completed M1 structure in the aligned direction. This is a live price/structure trigger, not a retest or setup confirmation.
7. Calculate a provisional protective stop from recent M1 structure and current spread/volatility. Reject malformed quotes, excessive spread, or a stop distance that is disproportionate to M1 volatility.
8. Return a BUY/SELL strategy action with its price, candle-time, trend and structure evidence. If conditions do not align, return HOLD; zero trades is a valid outcome.

The current implementation uses 20-80 completed candles per timeframe for indicator context. That is not Long setup validation; it is the minimum input required to calculate the Quick trend indicators.

## Feed interruption and recovery

- MT5 quote updates arrive on an independent one-second lane.
- The bridge's existing quote freshness window is 30 seconds. The Quick scanner uses that same limit rather than its former three-second limit.
- A short 3-6 second interruption does not terminate the scheduler, erase session ownership, or reset the trading cycle.
- A decision requiring a current executable quote is held once that quote expires. Cached candles may continue to provide historical context, but stale prices are never treated as executable prices.
- After quote recovery, recalculate the live direction and structure against the recovered quote before considering a new action.
- Existing-position reconciliation and management remain separate from new-entry scanning.

## Position basket and session model

Quick is designed to manage multiple independently calculated positions on the same instrument. The current development branch raises the session concurrency ceiling to ten, including pending entries. Aggregate account exposure and broker margin checks remain controlling constraints; the ceiling is not a requirement to open ten positions.

Each position is intended to have its own A/B/C/D profit objective. The session controller must also aggregate the position results and stop initiating new entries when the configured aggregate session objective is reached. Per-position target percentages, tier selection, realised/floating P/L accounting and equity-responsive volume sizing are the next implementation workstream; they are not yet complete in this branch.

Lot size must be recalculated from current equity and free margin, broker tick-value/contract metadata, stop distance, volume step, existing positions, pending commands and aggregate loss/exposure limits. Equity growth should increase potential volume capacity, not force larger positions. No fixed lot size or fixed trade count should be assumed.

## Execution boundary during validation

- Quick signal generation and strategy evaluation are separate from broker order submission.
- `BROKER_ORDER_SUBMISSION_ENABLED` and `QUICK_ENTRY_SUBMISSION_ENABLED` are both false in this validation branch. Quick and Long entry creation/delivery are blocked. The MT5 EA's demo/live order-entry switches also default to false, while demo/live position-management switches remain true.
- Position-management capability is kept separate from entry permission.
- No live permission is armed and no broker order is submitted by this work.
- The broker queue remains protected by authenticated account identity, session ownership, MT5 acknowledgement, broker volume/margin checks and account-wide exposure controls.

## Acceptance criteria

Before enabling broker entries, tests must cover:

- Intrabar BUY and SELL decisions before M1 close.
- M1/M5/M15 trend alignment and conflicting/sideways market holds.
- Price structure triggers and no-trigger holds.
- Quote delays of 3-6 seconds and expiry beyond the bridge freshness window.
- Recovery after temporary feed loss without losing session state.
- Per-position A/B/C/D targets and aggregate session target behaviour.
- Equity-responsive lot sizing and aggregate margin/exposure across a multi-position basket.
- Per-position closure, session closure, reconciliation and duplicate-command handling.

Then run the full Python suite, signer security contract, dashboard JavaScript checks, MQL5 compile, and forward DEMO validation. A strategy may legitimately make zero trades when its calculated price conditions do not align.

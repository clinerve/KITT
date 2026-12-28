# KITT Quick Price-Action Retest Strategy

**Status:** experimental; candidate generation only until the full test suite, MT5 compilation and forward DEMO acceptance pass.

## Operating model

- Instrument: XAUUSD only.
- Execution timeframe: M1, using closed candles.
- Context timeframe: M5, using closed candles.
- Quote source: authenticated MT5 XAUUSD quote updates, refreshed independently from the account heartbeat and rate-limited to one request per second.
- Strategy identity: `QUICK_PRICE_ACTION_RETEST`, version `1.1.0`.
- Quick signals are explicitly `QUICK` owned. Research/Long setup lifecycle is not reused.

## Zone construction

1. **Support/resistance:** detect confirmed M5 swing pivots using two candles on either side. Cluster repeated pivot prices within the maximum of 0.12 M5 ATR, twice the current spread, or five broker points. A cluster requires at least two independent pivot reactions.
2. **Supply/demand:** detect a compact three-candle base followed by a directional displacement candle. The base range must not exceed 1.20 M5 ATR; the displacement body must be at least 1.20 M5 ATR and close beyond the base boundary. A zone is discarded after a later candle traverses its distal boundary.
3. **Repeated touches:** two or three independent pivot reactions improve zone quality. Four or more are penalized because repeated tests can consume resting liquidity; touch count is not treated as proof that a level will hold.
4. Zones are built from recent closed M5 candles, not from an unconfirmed live candle.

## Entry confirmation

A candidate is considered only when all conditions hold:

- The authenticated MT5 quote is no more than three seconds old.
- Spread is no more than 0.15 M1 ATR.
- The latest closed M1 candle revisits the zone within a volatility/spread/point buffer.
- BUY requires a bullish lower-wick rejection; SELL requires a bearish upper-wick rejection. The rejection wick must be at least 1.2 times the candle body, and the close must be in the outer 35% of the candle range.
- BUY must close above the prior M1 high; SELL must close below the prior M1 low.
- A liquidity sweep/reclaim is scored as additional evidence. Counter-trend entries are rejected unless that sweep is present.
- M5 EMA 9/21 and latest close classify bullish, bearish or neutral context. Aligned trend adds confluence; a neutral reading does not invent a directional bias.
- Nearby XAUUSD $5 levels (or EURUSD 0.005 levels if that instrument is explicitly enabled in the scanner) are additional confluence, never a standalone entry.
- The current quote must still be near the same zone. A level touch alone is not an entry.

The scanner emits at most one best-scoring candidate per evaluation. Its deterministic opportunity ID prevents duplicate publication for the same symbol, direction, candle and zone. The score is a confluence filter, not a calibrated win probability.

## Protection and exit geometry

- Stop-loss is placed beyond the far edge of the zone and the rejection-candle extreme using a buffer based on 0.12 M1 ATR, 1.5 times spread, or three broker points, whichever is greatest.
- The stop distance must exceed twice the spread.
- Take-profit uses the nearest opposing zone when available; otherwise the experimental fallback is 1.8R.
- Minimum projected reward/risk is 1.5R.
- Signals expire after 90 seconds.
- Existing execution checks still revalidate quote drift, stop/target geometry, account-wide exposure, broker volume/margin constraints, session ownership and MT5 acknowledgement before queuing an order.

## Execution constraints retained

- One open position per instrument is enforced by the existing Quick entry guard; the session-level concurrency cap also counts pending entries.
- Repeated delivery of the same signal is idempotent; competing same-symbol pending entries are serialized and blocked.
- Position closures and session completion continue to require broker reconciliation, exact Quick magic/comment ownership, and a complete authenticated position/deal snapshot.
- Session target and hard-deadline logic stops new entries and moves the session into its closure lifecycle.
- REAL execution is not armed by this strategy. No EA safety switch is changed by the scanner.

## Throughput and validation limits

This is an M1 price-action strategy, not a high-frequency market-making system. Closed-candle confirmation limits fresh setup creation; the one-position-per-symbol guard means repeated XAUUSD entries are sequential, not an unrestricted burst of simultaneous positions. One-second quote updates improve quote freshness and order checks, but they do not turn a closed-candle strategy into tick-level signal generation. Do not promise a fixed number of trades per minute.

A retest is probabilistic: price can front-run, overshoot or never revisit a prior level. A repeated touch is not proof that the level will hold. The 1.5R geometry is a candidate filter, not evidence of positive expectancy.

Before enabling execution, validate with account-matched historical data and then forward DEMO testing across different volatility and spread regimes. Record trade count, net expectancy after commission/swap/slippage, profit factor, maximum drawdown, average hold time, fill quality, rejected/expired signals, partial fills, and recovery outcomes. Do not tune thresholds on the final holdout sample.

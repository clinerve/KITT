# KITT Quick Price-Action Retest Strategy

**Status:** experimental; candidate generation only until demo validation and terminal compilation are complete.

## Operating model

- Instrument: XAUUSD only.
- Execution timeframe: M1, using closed candles.
- Context timeframe: M5, using closed candles.
- Quote source: authenticated MT5 quote ticks, refreshed independently from the account heartbeat.
- Strategy identity: `QUICK_PRICE_ACTION_RETEST`, version `1.0.0`.
- Quick signals are explicitly `QUICK` owned. Research/Long setup lifecycle is not reused.

## Zone construction

1. **Support/resistance:** detect confirmed M5 swing pivots using two candles on either side. Cluster repeated pivot prices within the maximum of 0.12 M5 ATR, twice the current spread, or five broker points. A cluster requires at least two independent pivot reactions.
2. **Supply/demand:** detect a three-candle base followed by a directional displacement candle. The base range must not exceed 1.15 M5 ATR; the displacement body must be at least 1.25 M5 ATR and close beyond the base boundary. The base high/low define the zone.
3. Zones are built from recent closed M5 candles, not from an unconfirmed live candle.

## Entry confirmation

A candidate is considered only when all conditions hold:

- The current authenticated quote is no more than three seconds old.
- Spread is no more than 0.18 M1 ATR.
- The latest closed M1 candle revisits the zone within a volatility/spread/point buffer.
- BUY requires a bullish lower-wick rejection; SELL requires a bearish upper-wick rejection. The rejection wick must be at least 1.2 times the candle body, and the close must be in the outer 35% of the candle range.
- BUY must close above the prior M1 high; SELL must close below the prior M1 low.
- The current quote must still be near the same zone. A level touch alone is not an entry.

The scanner emits at most one best-scoring candidate per evaluation. Its deterministic opportunity ID prevents duplicate publication for the same symbol, direction, candle and zone.

## Protection and exit geometry

- Stop-loss is placed beyond the far edge of the zone using a buffer based on 0.12 M1 ATR, 1.5 times spread, or three broker points, whichever is greatest.
- The stop distance must exceed twice the spread.
- Take-profit uses the nearest opposing zone when available; otherwise the experimental fallback is 1.5R.
- Minimum projected reward/risk is 1.25R.
- Signals expire after 120 seconds.
- Existing execution checks still revalidate quote drift, stop/target geometry, account-wide exposure, broker volume/margin constraints, session ownership and MT5 acknowledgement before queuing an order.

## Execution constraints retained

- One open position per instrument is enforced by the existing Quick entry guard; the session-level concurrency cap also counts pending entries.
- Repeated delivery of the same signal is idempotent; competing same-symbol pending entries are serialized and blocked.
- Position closures and session completion continue to require broker reconciliation, exact Quick magic/comment ownership, and a complete authenticated position/deal snapshot.
- Session target and hard-deadline logic stops new entries and moves the session into its closure lifecycle.
- REAL execution is not armed by this strategy. No EA safety switch is changed by the scanner.

## Throughput and validation limits

This is an M1 price-action strategy, not a high-frequency market-making system. Closed-candle confirmation limits fresh setup creation; the one-position-per-symbol guard means repeated XAUUSD entries are sequential, not an unrestricted burst of simultaneous positions. Do not promise a fixed number of trades per minute.

A retest is probabilistic: price can front-run, overshoot or never revisit a prior level. A repeated touch is not proof that the level will hold. The 1.25R/1.5R geometry is a candidate filter, not evidence of positive expectancy.

Before enabling execution, validate with account-matched historical data and then forward DEMO testing across different volatility and spread regimes. Record trade count, net expectancy after commission/swap/slippage, profit factor, maximum drawdown, average hold time, fill quality, rejected/expired signals, partial fills, and recovery outcomes. Do not tune thresholds on the final holdout sample.

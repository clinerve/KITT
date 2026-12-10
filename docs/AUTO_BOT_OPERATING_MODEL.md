# KITT Auto Bot Operating Model

## Purpose

Auto Bot is the account-bound autonomous trading controller. It offers two policies over KITT's shared market intelligence, risk controls, portfolio state and execution services:

- **Quick Trading** — short-horizon analysis on M1/M5, frequent but risk-gated entries, a configured monetary session-profit target, and bounded concurrent positions.
- **Position Trading** — selective setups on M15/M30/H1/H4/D1, lower turnover and longer holding periods.

The mode changes entry cadence and setup strictness. It must not create a second, disconnected strategy engine.

## Activation contract

A user selects one active account, symbol, mode, timeframe, sizing profile, maximum concurrent positions and (for Quick Trading) a monetary session-profit target before activation. A session is persisted against the exact account ID and environment. Only one active Auto Bot session may exist per account.

DEMO activation requires:
- an active internal DEMO account;
- AUTONOMOUS_DEMO operating permission;
- an enabled, saved DEMO sizing profile;
- valid instrument/timeframe settings;
- all account and portfolio risk gates to pass.

LIVE selection is not LIVE arming. LIVE activation remains blocked until the selected Exness or Headway account is authenticated, identity-verified, connected through the local MT5 bridge, and protected by live risk, idempotent order, reconciliation and audit controls. No DEMO fallback is permitted.

## Quick Trading profit-target state machine

The target is a monetary amount in the DEMO account currency, not a market-price level.

1. On activation, persist the account's starting equity.
2. Calculate session P&L as current account equity minus starting equity. Equity includes realised balance changes and current marked floating P&L; broker fees/spread must be represented by the execution ledger when available.
3. When net session P&L first reaches or exceeds the target, atomically latch the session into MANAGE_ONLY.
4. MANAGE_ONLY is irreversible for that session. A later equity retracement must never re-enable entries.
5. Keep managing every existing position using its protective stop, target, portfolio risk and exit logic.
6. When all positions are closed, mark the session COMPLETED.

A separate configured session-loss limit moves the session to STOPPING: no new entries, manage existing positions, then settle to STOPPED when flat. Per-position stop-loss, account drawdown, margin and exposure limits remain independent and always take precedence.

## Stalled-trade management

An early exit is a recommendation, never a blind close. Initial configurable baseline:
- evaluate only closed candles;
- require at least five closed candles since entry;
- require maximum favourable excursion below 0.10R;
- permit an early small-loss exit only when current loss is positive and no more than 0.25R.

The engine must retain a hard stop-loss and normal target. Missing/stale market data means hold protective controls and block new entries; it must never fabricate a price or close a trade from stale data. This baseline requires validation against realistic spread, slippage and historical replay before being treated as optimal.

## Execution and safety invariants

- DEMO orders go only through the internal virtual account queue.
- LIVE orders go only through the selected broker adapter after explicit LIVE arming and all preflight/risk gates.
- Exactly one broker/account binding per profile; supported brokers are Exness and Headway.
- Only EURUSD and XAUUSD are supported canonical instruments.
- Quick/Position modes share a single portfolio/risk manager.
- No duplicate dispatch for the same setup/session; every order must have an idempotency key.
- Session state transitions are durable and atomic.
- No new entry is accepted unless session state is exactly RUNNING.
- Learning records closed outcomes. It must not autonomously alter production strategy parameters without a separately validated promotion process.

## Current implementation boundary

The session persistence and state-transition controller is being introduced in stages. It does not itself implement a continuous worker, automatic order dispatch, adaptive strategy training or LIVE execution. Those capabilities must be wired to fresh, source-pinned market events and validated independently before Auto Bot is described as fully autonomous.

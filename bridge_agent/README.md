# KITT MT5 Connector

KITT uses the native MQL5 Expert Advisor as its sole connector to the MetaTrader 5 terminal.

- EA source: [mql5/KITT_Telemetry_Bridge.mq5](mql5/KITT_Telemetry_Bridge.mq5)
- Execution module: [mql5/KITT_DemoExecution.mqh](mql5/KITT_DemoExecution.mqh)
- Setup, inputs, security model and validation: [mql5/README.md](mql5/README.md)
- Compile helper: [mql5/compile.ps1](mql5/compile.ps1)

The former Python terminal-side agent has been retired. Do not run a separate
Python MT5 polling process. The EA reads the already-authenticated terminal
session, signs its outbound requests, sends telemetry/candles, polls approved
signals and execution commands, and performs guarded broker-side actions.

## Architecture boundary

The MQL5 EA is the terminal connector. KITT's Python backend remains responsible
for bridge authentication, replay protection, profile/broker/account binding,
signal approval, risk checks, execution-command lifecycle, permissions and
position/deal reconciliation. Those backend components are required by the EA
and are not duplicate terminal agents.

Compile and attach the EA using the instructions in
[mql5/README.md](mql5/README.md). Use a Headway DEMO account for integration
validation. Do not test real-money entries during this stage.

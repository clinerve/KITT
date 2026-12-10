# KITT

Independent Algorithmic Market Research
and Paper Trading System.

## Version
0.1.0

## Current Mode
Paper Trading / Research Only

## Architecture
- Python
- FastAPI
- Pydantic Settings
- Modular services

## Auto Bot Architecture
The proposed three-section operating model (Quick Trading, Position Trading, and Portfolio Management), shared safety controls, monitoring model, and hosting architecture are documented in [docs/AUTO_BOT_OPERATING_MODEL.md](docs/AUTO_BOT_OPERATING_MODEL.md).

## Development Status
Foundation development. Existing feed, research, setup-lifecycle, demo-account, risk, and position-monitor services are building blocks; the continuous Auto Bot worker and unified section orchestration are not yet complete.

## Safety
Live broker execution is disabled. Autonomous operation is limited to paper simulation.

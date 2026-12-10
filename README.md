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
Foundation development. The Auto Bot monitoring foundation, persisted session/configuration API, background worker, and Trading Zone controls are now present. Automated simulated entries/exits, provider ingestion inside the worker, session objective enforcement, portfolio aggregation, and deployment remain incomplete.

## Safety
Live broker execution is disabled. Autonomous operation is limited to paper simulation.

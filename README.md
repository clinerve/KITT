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
Foundation development. The Auto Bot monitoring foundation, persisted session/configuration API, background worker, fresh-provider ingestion and data-quality gate, read-only portfolio snapshot, and Trading Zone controls are now present. Automated simulated entries/exits, session objective enforcement, cross-section exposure aggregation, and deployment remain incomplete.

## Safety
Live broker execution is disabled. Autonomous operation is limited to paper simulation.

from typing import Any, TypedDict


class StrategyCandidate(TypedDict):
    name: str
    description: str
    base_version: str
    symbol: str
    timeframe: str
    parameters: dict[str, Any]


class ResearchRun(TypedDict):
    run_type: str
    symbol: str
    timeframe: str
    dataset_fingerprint: str
    period_start: str
    period_end: str
    trade_ids: list[str]
    trade_results: list[float]
    candidate_id: int | None
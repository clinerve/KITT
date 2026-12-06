
from __future__ import annotations

from app.market_data.providers.http_json import HTTPJSONMarketDataProvider


def get_provider(provider_name: str = "http_json"):
    name = provider_name.strip().lower()

    if name == "http_json":
        return HTTPJSONMarketDataProvider()

    raise ValueError(f"Unsupported market-data provider: {name}")


def list_providers() -> list[dict]:
    provider = HTTPJSONMarketDataProvider()
    return [provider.health_check()]

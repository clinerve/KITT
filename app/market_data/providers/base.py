
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class MarketDataProvider(ABC):
    """Common interface for external market-data sources."""

    provider_name = "unknown"

    @abstractmethod
    def fetch_candles(
        self,
        symbol: str,
        timeframe: str,
        limit: int = 300,
    ) -> list[dict[str, Any]]:
        raise NotImplementedError

    def health_check(self) -> dict:
        return {
            "provider": self.provider_name,
            "configured": True,
            "status": "unknown",
            "message": "Provider health check is not implemented.",
        }

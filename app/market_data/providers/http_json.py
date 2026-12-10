
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from dotenv import load_dotenv

from app.market_data.providers.base import MarketDataProvider


# The provider reads os.environ directly, so explicitly load the project .env.
# Existing process environment variables take precedence by default.
load_dotenv()


class HTTPJSONMarketDataProvider(MarketDataProvider):
    provider_name = "http_json"

    def __init__(self):
        self.endpoint = os.getenv("KITT_MARKET_DATA_URL", "").strip()
        self.token = os.getenv("KITT_MARKET_DATA_TOKEN", "").strip()
        self.timeout = max(
            3,
            min(int(os.getenv("KITT_MARKET_DATA_TIMEOUT", "15")), 60),
        )

        self.candles_path = os.getenv(
            "KITT_MARKET_DATA_CANDLES_PATH", "candles"
        )
        self.field_map = {
            "timestamp": os.getenv("KITT_FIELD_TIMESTAMP", "timestamp"),
            "open": os.getenv("KITT_FIELD_OPEN", "open"),
            "high": os.getenv("KITT_FIELD_HIGH", "high"),
            "low": os.getenv("KITT_FIELD_LOW", "low"),
            "close": os.getenv("KITT_FIELD_CLOSE", "close"),
            "volume": os.getenv("KITT_FIELD_VOLUME", "volume"),
            "is_closed": os.getenv("KITT_FIELD_IS_CLOSED", "is_closed"),
        }

    def _configured(self) -> bool:
        return bool(self.endpoint)

    def _build_url(self, symbol: str, timeframe: str, limit: int) -> str:
        if not self.endpoint.startswith("https://"):
            raise ValueError("Market-data endpoint must use HTTPS.")

        params = urllib.parse.urlencode({
            "symbol": symbol,
            "timeframe": timeframe,
            "limit": limit,
        })

        separator = "&" if "?" in self.endpoint else "?"
        return f"{self.endpoint}{separator}{params}"

    def _extract_candles(self, payload: Any) -> list[dict]:
        current = payload

        if self.candles_path:
            for key in self.candles_path.split("."):
                if not isinstance(current, dict) or key not in current:
                    raise ValueError(
                        f"Response does not contain '{self.candles_path}'."
                    )
                current = current[key]

        if not isinstance(current, list):
            raise ValueError("Provider candle response must be a list.")

        return current

    def fetch_candles(
        self,
        symbol: str,
        timeframe: str,
        limit: int = 300,
    ) -> list[dict]:
        if not self._configured():
            raise RuntimeError("No market-data endpoint is configured.")

        limit = max(1, min(int(limit), 2000))
        url = self._build_url(symbol, timeframe, limit)

        headers = {
            "Accept": "application/json",
            "User-Agent": "KITT-Market-Research/1.0",
        }

        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"

        request = urllib.request.Request(
            url,
            headers=headers,
            method="GET",
        )

        try:
            with urllib.request.urlopen(
                request,
                timeout=self.timeout,
            ) as response:
                if response.status != 200:
                    raise RuntimeError(
                        f"Provider returned HTTP {response.status}."
                    )
                payload = json.loads(response.read().decode("utf-8"))

        except urllib.error.HTTPError as exc:
            raise RuntimeError(
                f"Market-data provider returned HTTP {exc.code}."
            ) from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(
                f"Market-data provider connection failed: {exc.reason}"
            ) from exc
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                "Market-data provider returned invalid JSON."
            ) from exc

        raw_candles = self._extract_candles(payload)
        normalized = []

        for row in raw_candles:
            if not isinstance(row, dict):
                continue

            candle = {}
            for standard_name, provider_name in self.field_map.items():
                candle[standard_name] = row.get(provider_name)

            normalized.append(candle)

        return normalized

    def health_check(self) -> dict:
        return {
            "provider": self.provider_name,
            "configured": self._configured(),
            "status": "configured" if self._configured() else "not_configured",
            "message": (
                "Endpoint configured. A successful fetch is still required "
                "to confirm feed availability."
                if self._configured()
                else "Set KITT_MARKET_DATA_URL to configure a provider."
            ),
        }

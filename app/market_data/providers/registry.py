"""Market-data provider registry.

KITT's market-data authority is the authenticated MT5 Expert Advisor bridge.
External pull providers are deliberately not registered.
"""
from __future__ import annotations


def get_provider(provider_name: str = "mt5_ea"):
    name = str(provider_name or "").strip().lower()
    if name != "mt5_ea":
        raise ValueError(
            "KITT accepts market data only from its authenticated MT5 bridge; "
            "external market-data providers are disabled."
        )
    raise RuntimeError(
        "The MT5 bridge is push-only. Candles must arrive through the "
        "authenticated MT5 telemetry endpoint, not a pull-ingestion request."
    )


def list_providers() -> list[dict]:
    return [{
        "provider": "mt5_ea",
        "configured": True,
        "status": "bridge_push_only",
        "message": (
            "MT5 Expert Advisor is the sole market-data authority. "
            "Live candles are accepted only through authenticated bridge telemetry."
        ),
    }]

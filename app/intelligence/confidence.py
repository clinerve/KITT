
from __future__ import annotations

from typing import Any


def _valid_direction(value: Any) -> str:
    text = str(value or "").lower()
    return text if text in {"bullish", "bearish", "neutral"} else "unknown"


def calculate_evidence_score(
    trend: str = "unknown",
    structure: str = "unknown",
    momentum: str = "unknown",
    volatility: str = "unknown",
    timeframe_agreement: str = "unknown",
    data_quality: str = "unknown",
) -> dict:
    components = {
        "trend": (_valid_direction(trend), 20),
        "structure": (_valid_direction(structure), 20),
        "momentum": (_valid_direction(momentum), 15),
        "volatility": (str(volatility).lower(), 10),
        "timeframe_agreement": (str(timeframe_agreement).lower(), 20),
        "data_quality": (str(data_quality).lower(), 15),
    }

    positive = 0
    available_weight = 0
    evidence = {}

    for name, (value, weight) in components.items():
        available = value not in {"unknown", "unavailable", "missing"}
        available_weight += weight if available else 0

        if name == "data_quality":
            points = weight if value in {"healthy", "good"} else 0
        elif name == "volatility":
            points = weight if value in {"normal", "favourable"} else 0
        elif name == "timeframe_agreement":
            points = weight if value in {"bullish", "bearish", "aligned"} else 0
        else:
            points = weight if value in {"bullish", "bearish"} else 0

        if available:
            positive += points

        evidence[name] = {
            "value": value,
            "weight": weight,
            "available": available,
            "points": points if available else None,
        }

    score = round((positive / available_weight) * 100, 1) if available_weight else None

    return {
        "score_type": "research_evidence_score",
        "score": score,
        "available_weight": available_weight,
        "maximum_weight": 100,
        "coverage_percent": round(available_weight, 1),
        "label": (
            "insufficient_evidence" if score is None or available_weight < 60
            else "strong_evidence_alignment" if score >= 75
            else "moderate_evidence_alignment" if score >= 50
            else "weak_evidence_alignment"
        ),
        "components": evidence,
        "warning": (
            "This is not a win probability, forecast accuracy, or guarantee "
            "of future performance."
        ),
    }

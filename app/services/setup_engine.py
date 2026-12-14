
from __future__ import annotations

import hashlib
import json
import math
import sqlite3

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.services.market_data import get_market_data


ROOT = Path(__file__).resolve().parents[2]
DATABASE_PATH = ROOT / "storage" / "kitt.db"

TIMEFRAME_MINUTES = {
    "M1": 1,
    "M5": 5,
    "M15": 15,
    "M30": 30,
    "H1": 60,
    "H4": 240,
    "D1": 1440,
    "W1": 10080,
}

SETUP_VERSION = "1.2.0"
STRATEGY_NAME = "KITT Multi-Timeframe Confluence Research"
MIN_SETUP_SCORE = 75
DAILY_SETUP_TARGET = 3


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utc_now().isoformat()


def database_connection():
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(
        str(DATABASE_PATH),
        timeout=20,
    )

    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA foreign_keys=ON")

    return connection


def initialise_setup_schema() -> None:
    with database_connection() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS kitt_research_setups (
                id TEXT PRIMARY KEY,
                fingerprint TEXT NOT NULL UNIQUE,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                direction TEXT NOT NULL,
                status TEXT NOT NULL,
                strategy_name TEXT NOT NULL,
                strategy_version TEXT NOT NULL,
                score INTEGER NOT NULL,
                entry_price REAL,
                stop_loss REAL,
                target_1 REAL,
                target_2 REAL,
                target_3 REAL,
                risk_reward_1 REAL,
                risk_reward_2 REAL,
                risk_reward_3 REAL,
                atr REAL,
                rsi REAL,
                ema_fast REAL,
                ema_slow REAL,
                reasoning TEXT NOT NULL,
                invalidation TEXT,
                source TEXT,
                candle_timestamp TEXT,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )

        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS
            idx_kitt_setups_symbol_timeframe
            ON kitt_research_setups(symbol, timeframe)
            """
        )

        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS
            idx_kitt_setups_status_created
            ON kitt_research_setups(status, created_at)
            """
        )

        connection.commit()


def ema(values: list[float], period: int) -> float | None:
    if len(values) < period:
        return None

    multiplier = 2 / (period + 1)
    result = sum(values[:period]) / period

    for value in values[period:]:
        result = (
            value * multiplier
            + result * (1 - multiplier)
        )

    return result


def calculate_rsi(
    closes: list[float],
    period: int = 14,
) -> float | None:
    if len(closes) < period + 1:
        return None

    changes = [
        closes[index] - closes[index - 1]
        for index in range(1, len(closes))
    ]

    gains = [
        max(change, 0)
        for change in changes
    ]

    losses = [
        abs(min(change, 0))
        for change in changes
    ]

    average_gain = sum(gains[:period]) / period
    average_loss = sum(losses[:period]) / period

    for index in range(period, len(changes)):
        average_gain = (
            average_gain * (period - 1)
            + gains[index]
        ) / period

        average_loss = (
            average_loss * (period - 1)
            + losses[index]
        ) / period

    if average_loss == 0:
        return 100.0

    relative_strength = average_gain / average_loss

    return 100 - (100 / (1 + relative_strength))


def calculate_atr(
    candles: list[dict[str, Any]],
    period: int = 14,
) -> float | None:
    if len(candles) < period + 1:
        return None

    true_ranges = []

    for index in range(1, len(candles)):
        current = candles[index]
        previous = candles[index - 1]

        high = float(current["high"])
        low = float(current["low"])
        previous_close = float(previous["close"])

        true_ranges.append(
            max(
                high - low,
                abs(high - previous_close),
                abs(low - previous_close),
            )
        )

    if len(true_ranges) < period:
        return None

    value = sum(true_ranges[:period]) / period

    for current_range in true_ranges[period:]:
        value = (
            value * (period - 1) + current_range
        ) / period

    return value


def safe_float(value: Any) -> float | None:
    try:
        result = float(value)

        if math.isfinite(result):
            return result

    except (TypeError, ValueError):
        pass

    return None


def candle_fingerprint(
    symbol: str,
    timeframe: str,
    timestamp: str,
    direction: str,
) -> str:
    raw = (
        f"{symbol}|{timeframe}|{timestamp}|"
        f"{direction}|{SETUP_VERSION}"
    )

    return hashlib.sha256(
        raw.encode("utf-8")
    ).hexdigest()


def expiry_timeframe(timeframe: str) -> timedelta:
    minutes = TIMEFRAME_MINUTES[timeframe]

    return timedelta(minutes=minutes * 8)


def calculate_score(
    direction: str,
    fast_ema: float,
    slow_ema: float,
    rsi: float,
    close: float,
    previous_high: float,
    previous_low: float,
) -> tuple[int, list[str]]:
    score = 0
    reasons = []

    if direction == "BUY":
        if fast_ema > slow_ema:
            score += 30
            reasons.append("Fast EMA is above slow EMA.")

        if close > fast_ema:
            score += 15
            reasons.append("Price is above the fast EMA.")

        if 50 <= rsi <= 68:
            score += 20
            reasons.append("RSI supports positive momentum.")

        if close > previous_high:
            score += 25
            reasons.append("Latest close broke above the preceding 20-candle swing high.")

        if close > slow_ema:
            score += 10
            reasons.append("Price is above the slow EMA.")

    elif direction == "SELL":
        if fast_ema < slow_ema:
            score += 30
            reasons.append("Fast EMA is below slow EMA.")

        if close < fast_ema:
            score += 15
            reasons.append("Price is below the fast EMA.")

        if 32 <= rsi <= 50:
            score += 20
            reasons.append("RSI supports negative momentum.")

        if close < previous_low:
            score += 25
            reasons.append("Latest close broke below the preceding 20-candle swing low.")

        if close < slow_ema:
            score += 10
            reasons.append("Price is below the slow EMA.")

    return min(score, 100), reasons


def build_setup(
    symbol: str,
    timeframe: str,
    candles: list[dict[str, Any]],
) -> dict[str, Any]:
    if len(candles) < 100:
        raise ValueError(
            "At least 100 candles are required."
        )

    normalised = []

    for candle in candles:
        try:
            item = {
                "timestamp": str(candle.get("timestamp", "")),
                "open": float(candle["open"]),
                "high": float(candle["high"]),
                "low": float(candle["low"]),
                "close": float(candle["close"]),
                "source": str(candle.get("source", "unknown")),
            }

            if not all(
                math.isfinite(item[key])
                for key in ("open", "high", "low", "close")
            ):
                continue

            if (
                item["high"] < item["low"]
                or item["high"] < max(item["open"], item["close"])
                or item["low"] > min(item["open"], item["close"])
            ):
                continue

            normalised.append(item)

        except (KeyError, TypeError, ValueError):
            continue

    if len(normalised) < 100:
        raise ValueError(
            "Not enough valid OHLC candles after validation."
        )

    closes = [item["close"] for item in normalised]

    fast_ema = ema(closes, 20)
    slow_ema = ema(closes, 50)
    rsi = calculate_rsi(closes, 14)
    atr = calculate_atr(normalised, 14)

    if any(
        value is None
        for value in (fast_ema, slow_ema, rsi, atr)
    ):
        raise ValueError(
            "Indicator calculation could not be completed."
        )

    latest = normalised[-1]
    previous = normalised[-2]

    close = latest["close"]

    direction = "WAIT"

    if fast_ema > slow_ema and close > fast_ema and rsi >= 50:
        direction = "BUY"

    elif fast_ema < slow_ema and close < fast_ema and rsi <= 50:
        direction = "SELL"

    structure_window = normalised[-21:-1]
    structure_high = max(item["high"] for item in structure_window)
    structure_low = min(item["low"] for item in structure_window)

    score, reasoning = calculate_score(
        direction,
        fast_ema,
        slow_ema,
        rsi,
        close,
        structure_high,
        structure_low,
    )

    breakout_confirmed = (
        direction == "BUY" and close > structure_high
    ) or (
        direction == "SELL" and close < structure_low
    )
    status = (
        "PENDING"
        if (
            direction in {"BUY", "SELL"}
            and breakout_confirmed
            and score >= MIN_SETUP_SCORE
        )
        else "WAIT"
    )

    if direction in {"BUY", "SELL"} and not breakout_confirmed:
        reasoning.append(
            "Setup withheld: the latest close has not confirmed a breakout "
            "beyond the previous candle."
        )
    elif direction in {"BUY", "SELL"} and score < MIN_SETUP_SCORE:
        reasoning.append(
            f"Setup withheld: rule score {score} is below the "
            f"minimum quality threshold of {MIN_SETUP_SCORE}."
        )

    entry = stop = target_1 = target_2 = target_3 = None
    rr_1 = rr_2 = rr_3 = None

    if status == "PENDING":
        risk_distance = atr * 1.5

        if direction == "BUY":
            stop = close - risk_distance
            target_1 = close + risk_distance
            target_2 = close + risk_distance * 2
            target_3 = close + risk_distance * 3

        else:
            stop = close + risk_distance
            target_1 = close - risk_distance
            target_2 = close - risk_distance * 2
            target_3 = close - risk_distance * 3

        entry = close

        rr_1 = 1.0
        rr_2 = 2.0
        rr_3 = 3.0

        reasoning.append(
            "Hypothetical levels use an ATR-based research model."
        )

    if direction == "WAIT":
        reasoning.append(
            "The current conditions do not meet the research setup threshold."
        )

    reasoning.append(
        "The score measures rule alignment, not probability of profit."
    )

    timestamp = latest["timestamp"] or iso_now()

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "direction": direction,
        "status": status,
        "strategy_name": STRATEGY_NAME,
        "strategy_version": SETUP_VERSION,
        "score": score,
        "structure_confirmation": breakout_confirmed,
        "structure_lookback_candles": 20,
        "entry_price": entry,
        "stop_loss": stop,
        "target_1": target_1,
        "target_2": target_2,
        "target_3": target_3,
        "risk_reward_1": rr_1,
        "risk_reward_2": rr_2,
        "risk_reward_3": rr_3,
        "atr": atr,
        "rsi": rsi,
        "ema_fast": fast_ema,
        "ema_slow": slow_ema,
        "reasoning": reasoning,
        "invalidation": (
            "Review the setup if price closes beyond the "
            "opposing EMA structure or the ATR stop reference."
        ),
        "source": latest["source"],
        "candle_timestamp": timestamp,
    }


def persist_setup(setup: dict[str, Any]) -> dict[str, Any]:
    # WAIT is an internal research outcome, never a published setup.
    # Only complete directional plans enter the catalogue and lifecycle.
    if (
        str(setup.get("direction") or "").upper() not in {"BUY", "SELL"}
        or str(setup.get("status") or "").upper() not in {"PENDING", "ACTIVE"}
        or any(
            safe_float(setup.get(key)) is None or safe_float(setup.get(key)) <= 0
            for key in ("entry_price", "stop_loss", "target_1")
        )
    ):
        return {**setup, "id": None, "status": "NO_SETUP", "published": False}

    created = utc_now()
    expires = created + expiry_timeframe(setup["timeframe"])

    fingerprint = candle_fingerprint(
        setup["symbol"],
        setup["timeframe"],
        setup["candle_timestamp"],
        setup["direction"],
    )

    setup_id = fingerprint[:24]

    with database_connection() as connection:
        connection.execute(
            """
            INSERT OR IGNORE INTO kitt_research_setups (
                id, fingerprint, symbol, timeframe,
                direction, status, strategy_name,
                strategy_version, score, entry_price,
                stop_loss, target_1, target_2, target_3,
                risk_reward_1, risk_reward_2, risk_reward_3,
                atr, rsi, ema_fast, ema_slow, reasoning,
                invalidation, source, candle_timestamp,
                created_at, expires_at, updated_at
            )
            VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )
            """,
            (
                setup_id,
                fingerprint,
                setup["symbol"],
                setup["timeframe"],
                setup["direction"],
                setup["status"],
                setup["strategy_name"],
                setup["strategy_version"],
                setup["score"],
                setup["entry_price"],
                setup["stop_loss"],
                setup["target_1"],
                setup["target_2"],
                setup["target_3"],
                setup["risk_reward_1"],
                setup["risk_reward_2"],
                setup["risk_reward_3"],
                setup["atr"],
                setup["rsi"],
                setup["ema_fast"],
                setup["ema_slow"],
                json.dumps(setup["reasoning"]),
                setup["invalidation"],
                setup["source"],
                setup["candle_timestamp"],
                created.isoformat(),
                expires.isoformat(),
                created.isoformat(),
            ),
        )

        connection.commit()

        row = connection.execute(
            """
            SELECT * FROM kitt_research_setups
            WHERE fingerprint = ?
            """,
            (fingerprint,),
        ).fetchone()

        result = row_to_dict(row)

    if result is None:
        raise RuntimeError(
            "Persisted setup could not be retrieved."
        )

    from app.services.setup_lifecycle import create_setup

    create_setup(
        setup_id=result["id"],
        symbol=result["symbol"],
        timeframe=result["timeframe"],
        direction=result["direction"],
        setup_data=result,
    )

    return {**result, "published": True}


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None

    result = dict(row)

    try:
        result["reasoning"] = json.loads(
            result.get("reasoning") or "[]"
        )
    except (TypeError, json.JSONDecodeError):
        result["reasoning"] = []

    return result



def update_setup_lifecycle() -> int:
    from app.services.setup_lifecycle import (
        expire_generated_setups,
    )

    return expire_generated_setups(iso_now())


def setup_is_invalidated(setup: dict[str, Any], latest_close: float) -> bool:
    """Return whether a fresh verified close has crossed the setup stop reference."""
    close = safe_float(latest_close)
    stop = safe_float(setup.get("stop_loss"))
    direction = str(setup.get("direction", "")).upper()
    if close is None or stop is None or direction not in {"BUY", "SELL"}:
        return False
    return (direction == "BUY" and close <= stop) or (
        direction == "SELL" and close >= stop
    )


def parse_market_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def is_forex_session_open(now: datetime | None = None) -> bool:
    """Approximate the standard FX session using New York time and DST rules."""
    from zoneinfo import ZoneInfo

    current = (now or utc_now()).astimezone(ZoneInfo("America/New_York"))
    weekday = current.weekday()
    if weekday == 5:
        return False
    if weekday == 6:
        return current.hour >= 17
    if weekday == 4:
        return current.hour < 17
    return True


def market_data_freshness(
    candle_timestamp: Any,
    timeframe: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    timeframe = timeframe.upper()
    if timeframe not in TIMEFRAME_MINUTES:
        return {"status": "invalid_timeframe", "age_seconds": None}
    parsed = parse_market_timestamp(candle_timestamp)
    if parsed is None:
        return {"status": "invalid_timestamp", "age_seconds": None}
    current = now or utc_now()
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    age = (current.astimezone(timezone.utc) - parsed).total_seconds()
    if age < -60:
        return {"status": "future_timestamp", "age_seconds": age}
    max_age = max(300, TIMEFRAME_MINUTES[timeframe] * 120 + 120)
    if age > max_age:
        return {
            "status": "market_closed" if not is_forex_session_open(current) else "stale_feed",
            "age_seconds": age,
            "max_age_seconds": max_age,
        }
    return {"status": "fresh", "age_seconds": max(0, age), "max_age_seconds": max_age}


def monitor_and_refresh_setups(
    symbol: str,
    timeframe: str,
    limit: int = 500,
    source: str | None = None,
) -> dict[str, Any]:
    """Invalidate breached setups only from fresh verified data, then search for a replacement."""
    from app.services.setup_lifecycle import list_setups as list_lifecycle_setups
    from app.services.setup_lifecycle import transition_setup

    symbol = symbol.strip().upper()
    timeframe = timeframe.strip().upper()
    candles = get_market_data(
        symbol,
        timeframe,
        min(max(int(limit), 100), 5000),
        closed_only=True,
        source=source,
    )
    if not candles:
        return {
            "status": "feed_unavailable",
            "invalidated": [],
            "replacement": None,
            "reason": "No verified candles are available; no setup state was changed.",
        }
    latest = candles[-1]
    latest_close = safe_float(latest.get("close"))
    if latest_close is None:
        return {
            "status": "invalid_feed",
            "invalidated": [],
            "replacement": None,
            "reason": "Latest candle close is invalid; no setup state was changed.",
        }
    freshness = market_data_freshness(latest.get("timestamp"), timeframe)
    if freshness["status"] != "fresh":
        return {
            "status": freshness["status"],
            "invalidated": [],
            "replacement": None,
            "latest_timestamp": latest.get("timestamp"),
            "feed_age_seconds": freshness.get("age_seconds"),
            "reason": "Market data is not fresh enough to invalidate setups or discover replacements.",
        }

    invalidated = []
    for setup in list_lifecycle_setups(limit=500):
        if setup.get("symbol") != symbol or setup.get("timeframe") != timeframe:
            continue
        if setup.get("status") not in {"PENDING", "ACTIVE"}:
            continue
        data = setup.get("setup") or {}
        if setup_is_invalidated(data, latest_close):
            transition_setup(
                setup["setup_id"],
                "INVALIDATED",
                f"Verified {timeframe} close crossed the setup stop reference.",
            )
            invalidated.append(setup["setup_id"])

    replacement = generate_setup(
        symbol, timeframe, limit, closed_only=True, source=source,
    )
    return {
        "status": "completed",
        "latest_close": latest_close,
        "invalidated": invalidated,
        "replacement": replacement,
        "replacement_status": replacement.get("status"),
        "replacement_is_new": replacement.get("id") not in invalidated,
        "monitoring_mode": "RESEARCH_ONLY",
        "broker_orders_enabled": False,
    }




def higher_timeframes_for(timeframe: str) -> tuple[str, ...]:
    """Return context frames strictly above the selected execution timeframe."""
    return {
        "M1": ("M15", "H1", "H4"),
        "M5": ("M15", "H1", "H4"),
        "M15": ("H1", "H4", "D1"),
        "M30": ("H4", "D1"),
        "H1": ("H4", "D1"),
        "H4": ("D1", "W1"),
        "D1": ("W1",),
        "W1": (),
    }[timeframe]


def _context_bias(candles: list[dict[str, Any]]) -> str:
    """Classify a higher timeframe from trend and momentum, not a single candle."""
    valid = []
    for candle in candles or []:
        try:
            values = [float(candle[key]) for key in ("open", "high", "low", "close")]
            if not all(math.isfinite(value) for value in values):
                continue
            if values[1] < max(values[0], values[3]) or values[2] > min(values[0], values[3]):
                continue
            valid.append({"open": values[0], "high": values[1], "low": values[2], "close": values[3]})
        except (KeyError, TypeError, ValueError):
            continue
    if len(valid) < 60:
        return "UNAVAILABLE"
    closes = [item["close"] for item in valid]
    fast = ema(closes, 20)
    slow = ema(closes, 50)
    rsi = calculate_rsi(closes, 14)
    if fast is None or slow is None or rsi is None:
        return "UNAVAILABLE"
    if fast > slow and closes[-1] > fast and rsi >= 50:
        return "BUY"
    if fast < slow and closes[-1] < fast and rsi <= 50:
        return "SELL"
    return "NEUTRAL"


def apply_strategy_confluence(
    setup: dict[str, Any],
    context: dict[str, str],
) -> dict[str, Any]:
    """Fail closed unless trend, momentum, structure, volatility and HTF context agree."""
    direction = str(setup.get("direction") or "WAIT").upper()
    reasons = list(setup.get("reasoning") or [])
    for frame, bias in context.items():
        reasons.append(f"Higher-timeframe context {frame}: {bias}.")
    if direction not in {"BUY", "SELL"} or setup.get("status") != "PENDING":
        setup["strategy_checks"] = {
            "trend": "not_qualified",
            "momentum": "not_qualified",
            "structure": "not_qualified",
            "volatility": "not_qualified",
        }
        setup["timeframe_context"] = context
        setup["reasoning"] = reasons
        return setup

    atr = safe_float(setup.get("atr"))
    entry = safe_float(setup.get("entry_price"))
    rsi = safe_float(setup.get("rsi"))
    fast = safe_float(setup.get("ema_fast"))
    slow = safe_float(setup.get("ema_slow"))
    volatility_pct = (atr / entry * 100) if atr and entry else None
    checks = {
        "trend": fast is not None and slow is not None and (
            fast > slow if direction == "BUY" else fast < slow
        ),
        "momentum": rsi is not None and (
            50 <= rsi <= 68 if direction == "BUY" else 32 <= rsi <= 50
        ),
        "structure": setup.get("structure_confirmation") is True and setup.get("score", 0) >= MIN_SETUP_SCORE,
        "volatility": volatility_pct is not None and 0 < volatility_pct <= 2.0,
    }
    frames = list(context.values())
    available = [bias for bias in frames if bias in {"BUY", "SELL"}]
    required = 1 if len(context) == 1 else 2
    aligned = sum(1 for bias in available if bias == direction)
    opposed = sum(1 for bias in available if bias in {"BUY", "SELL"} and bias != direction)
    context_ok = len(available) >= required and aligned >= required and opposed == 0
    setup["strategy_checks"] = {key: ("PASS" if value else "FAIL") for key, value in checks.items()}
    for check_name, passed in checks.items():
        reasons.append(f"Confluence check {check_name}: {'PASS' if passed else 'FAIL'}.")
    setup["timeframe_context"] = context
    setup["context_agreement"] = {
        "aligned": aligned, "opposed": opposed, "available": len(available),
        "required": required, "status": "AGREED" if context_ok else "NOT_CONFIRMED",
    }
    failed = [key for key, passed in checks.items() if not passed]
    if failed or not context_ok:
        setup["status"] = "WAIT"
        setup["entry_price"] = None
        setup["stop_loss"] = None
        setup["target_1"] = None
        setup["target_2"] = None
        setup["target_3"] = None
        setup["risk_reward_1"] = None
        setup["risk_reward_2"] = None
        setup["risk_reward_3"] = None
        if failed:
            reasons.append("Trade plan withheld: strategy checks failed: " + ", ".join(failed) + ".")
        if not context_ok:
            reasons.append(
                f"Trade plan withheld: higher-timeframe context aligned {aligned}/{len(available)} "
                f"available directional frames; {required} aligned frames are required and opposing "
                "directional evidence is not accepted."
            )
    else:
        reasons.append(
            f"Strategy confluence passed: trend, momentum, breakout structure and volatility; "
            f"{aligned} higher timeframes agree with {direction}."
        )
    reasons.append("Higher-timeframe context is a confirmation filter, not a promise of future price direction.")
    setup["reasoning"] = reasons
    return setup


def generate_setup(
    symbol: str,
    timeframe: str,
    limit: int = 500,
    closed_only: bool = True,
    source: str | None = None,
    through_timestamp: str | None = None,
) -> dict[str, Any]:
    symbol = symbol.upper()
    timeframe = timeframe.upper()

    if symbol not in {"EURUSD", "XAUUSD"}:
        raise ValueError("Unsupported symbol.")

    if timeframe not in TIMEFRAME_MINUTES:
        raise ValueError("Unsupported timeframe.")

    initialise_setup_schema()
    update_setup_lifecycle()

    candles = get_market_data(
        symbol,
        timeframe,
        min(max(limit, 100), 5000),
        closed_only=closed_only,
        source=source,
        through_timestamp=through_timestamp,
    )

    if not candles:
        raise ValueError(
            f"No stored candles available for {symbol} {timeframe}."
        )

    candidate_freshness = market_data_freshness(
        candles[-1].get("timestamp"), timeframe,
    )
    if candidate_freshness["status"] != "fresh":
        raise ValueError(
            f"Candidate timeframe data is not fresh ({candidate_freshness['status']}); "
            "KITT will not publish a trade plan from stale candles."
        )

    setup = build_setup(
        symbol,
        timeframe,
        candles,
    )

    context_frames = higher_timeframes_for(timeframe)
    context = {}
    for context_timeframe in context_frames:
        context_candles = get_market_data(
            symbol,
            context_timeframe,
            300,
            closed_only=True,
            source=source,
        )
        context_freshness = market_data_freshness(
            context_candles[-1].get("timestamp"), context_timeframe,
        ) if context_candles else {"status": "unavailable"}
        context[context_timeframe] = (
            _context_bias(context_candles)
            if context_freshness["status"] == "fresh"
            else "STALE_OR_UNAVAILABLE"
        )

    if not context_frames:
        setup["status"] = "WAIT"
        setup["entry_price"] = None
        setup["stop_loss"] = None
        setup["target_1"] = None
        setup["target_2"] = None
        setup["target_3"] = None
        setup["risk_reward_1"] = None
        setup["risk_reward_2"] = None
        setup["risk_reward_3"] = None
        setup["reasoning"].append(
            "Trade plan withheld: W1 has no higher timeframe available for independent context confirmation."
        )
        setup["timeframe_context"] = {}
        setup["context_agreement"] = {"status": "NOT_AVAILABLE"}
    else:
        setup = apply_strategy_confluence(setup, context)

    return persist_setup(setup)


def list_setups(
    symbol: str | None = None,
    timeframe: str | None = None,
    status: str | None = None,
    limit: int = 100,
    source: str | None = None,
) -> list[dict[str, Any]]:
    initialise_setup_schema()
    update_setup_lifecycle()

    conditions = []
    parameters: list[Any] = []

    if symbol:
        conditions.append("symbol = ?")
        parameters.append(symbol.upper())

    if timeframe:
        conditions.append("timeframe = ?")
        parameters.append(timeframe.upper())

    if status:
        conditions.append("status = ?")
        parameters.append(status.upper())

    if source:
        conditions.append("source = ?")
        parameters.append(source.strip())

    where_clause = (
        "WHERE " + " AND ".join(conditions)
        if conditions else ""
    )

    query = f"""
        SELECT * FROM kitt_research_setups
        {where_clause}
        ORDER BY created_at DESC
        LIMIT ?
    """

    parameters.append(min(max(limit, 1), 500))

    with database_connection() as connection:
        rows = connection.execute(
            query,
            parameters,
        ).fetchall()

    return [
        row_to_dict(row)
        for row in rows
    ]


def get_setup(setup_id: str) -> dict[str, Any] | None:
    initialise_setup_schema()
    update_setup_lifecycle()

    with database_connection() as connection:
        row = connection.execute(
            """
            SELECT * FROM kitt_research_setups
            WHERE id = ?
            """,
            (setup_id,),
        ).fetchone()

    return row_to_dict(row)


def setup_summary() -> dict[str, Any]:
    initialise_setup_schema()
    update_setup_lifecycle()

    today = utc_now().date().isoformat()

    with database_connection() as connection:
        rows = connection.execute(
            """
            SELECT status, COUNT(*) AS total
            FROM kitt_research_setups
            GROUP BY status
            """
        ).fetchall()
        daily_row = connection.execute(
            """
            SELECT COUNT(*) AS total
            FROM kitt_research_setups
            WHERE substr(created_at, 1, 10) = ?
              AND strategy_version = ?
              AND direction IN ('BUY', 'SELL')
              AND status IN ('PENDING', 'ACTIVE')
              AND entry_price IS NOT NULL
              AND stop_loss IS NOT NULL
              AND target_1 IS NOT NULL
            """,
            (today, SETUP_VERSION),
        ).fetchone()

    counts = {
        row["status"]: row["total"]
        for row in rows
    }
    today_qualified = int(daily_row["total"] if daily_row else 0)

    return {
        "total": sum(counts.values()),
        "pending": counts.get("PENDING", 0),
        "active": counts.get("ACTIVE", 0),
        "wait": counts.get("WAIT", 0),
        "expired": counts.get("EXPIRED", 0),
        "invalidated": counts.get("INVALIDATED", 0),
        "completed": counts.get("COMPLETED", 0),
        "daily_target": DAILY_SETUP_TARGET,
        "today_qualified": today_qualified,
        "remaining_to_target": max(0, DAILY_SETUP_TARGET - today_qualified),
        "target_met": today_qualified >= DAILY_SETUP_TARGET,
        "daily_target_policy": (
            "The daily target is aspirational. KITT never lowers its "
            "quality threshold to produce more setups."
        ),
        "minimum_setup_score": MIN_SETUP_SCORE,
        "strategy": STRATEGY_NAME,
        "strategy_version": SETUP_VERSION,
    }

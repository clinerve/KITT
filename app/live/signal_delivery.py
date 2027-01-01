"""Account-scoped, read-only signal delivery shared by Demo and Live MT5.

Signals are published only by an internal caller that supplies an explicit
risk approval reference. Polling and acknowledgement never submit orders;
execution permissions are enforced by a separate environment-specific gate.
"""
from __future__ import annotations

import json
import math
import uuid
from datetime import datetime, timezone
from typing import Any

from app.db.database import get_connection
from app.live.accounts import get_profile_broker
from app.live.bridge import get_bridge_status
from app.services.setup_engine import market_data_freshness, MIN_SETUP_SCORE
from app.services.setup_lifecycle import get_setup as get_setup_lifecycle
from app.services.market_director import assess_market_entry_readiness

SIGNAL_STATES = {"QUEUED", "DELIVERED", "ACKNOWLEDGED", "REJECTED", "EXPIRED"}
ACK_STATES = {"RECEIVED", "REJECTED"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _source_matches_account(source: Any, binding: dict[str, Any]) -> bool:
    broker = str(binding.get("broker") or "").lower()
    account_id = str(binding.get("account_id") or "")
    return bool(broker and account_id and source in {
        f"mt5_bridge:{broker}:{account_id}",
        f"mt5_ea:{broker}:{account_id}",
    })


def _matching_terminal(binding: dict[str, Any], bridge: dict[str, Any]) -> bool:
    """Require a fresh authenticated terminal; signal delivery is shared by Demo and Live."""
    server = str(bridge.get("server") or "").strip()
    expected_server = str(binding.get("server_name") or "").strip()
    server_matches = bool(server) and (
        not expected_server or server.casefold() == expected_server.casefold()
    )
    return (
        bridge.get("connected") is True
        and bridge.get("authenticated") is True
        and bridge.get("broker") == binding.get("broker")
        and str(bridge.get("account_id") or "") == str(binding.get("account_id") or "")
        and server_matches
    )


def initialise_signal_delivery_schema() -> None:
    with get_connection() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS live_bridge_signals (
                signal_id TEXT PRIMARY KEY,
                profile_id TEXT NOT NULL,
                owner_strategy TEXT NOT NULL DEFAULT 'QUICK' CHECK(owner_strategy IN ('QUICK','LONG')),
                broker TEXT NOT NULL,
                account_id TEXT NOT NULL,
                server_name TEXT NOT NULL DEFAULT '',
                setup_id TEXT NOT NULL,
                approval_ref TEXT NOT NULL,
                risk_assessment_json TEXT NOT NULL DEFAULT '{}',
                symbol TEXT NOT NULL CHECK(symbol IN ('EURUSD','XAUUSD')),
                direction TEXT NOT NULL CHECK(direction IN ('BUY','SELL')),
                timeframe TEXT NOT NULL,
                entry_price REAL NOT NULL,
                stop_loss REAL NOT NULL,
                target_1 REAL,
                target_2 REAL,
                target_3 REAL,
                score INTEGER NOT NULL,
                strategy_name TEXT NOT NULL,
                strategy_version TEXT NOT NULL,
                candle_timestamp TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('QUEUED','DELIVERED','ACKNOWLEDGED','REJECTED','EXPIRED')),
                delivery_count INTEGER NOT NULL DEFAULT 0,
                acknowledgement TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(profile_id, setup_id)
            )
        """)
        columns = {row["name"] for row in db.execute("PRAGMA table_info(live_bridge_signals)").fetchall()}
        if "risk_assessment_json" not in columns:
            db.execute("ALTER TABLE live_bridge_signals ADD COLUMN risk_assessment_json TEXT NOT NULL DEFAULT '{}'")
        if "owner_strategy" not in columns:
            db.execute("ALTER TABLE live_bridge_signals ADD COLUMN owner_strategy TEXT NOT NULL DEFAULT 'QUICK'")
        if "server_name" not in columns:
            db.execute("ALTER TABLE live_bridge_signals ADD COLUMN server_name TEXT NOT NULL DEFAULT ''")
        db.execute("""CREATE INDEX IF NOT EXISTS idx_live_bridge_signals_poll
            ON live_bridge_signals(profile_id, state, expires_at, created_at)""")


def publish_approved_signal(
    profile_id: str,
    setup: dict[str, Any],
    *,
    risk_assessment: dict[str, Any],
    approval_ref: str,
    owner_strategy: str = "QUICK",
) -> dict[str, Any]:
    """Publish only when the internal delivery-risk gate explicitly approves."""
    if owner_strategy not in {"QUICK", "LONG"}:
        raise ValueError("Signal owner strategy must be QUICK or LONG.")
    if (
        not isinstance(risk_assessment, dict)
        or risk_assessment.get("decision") not in (
            {"approved_for_delivery", "calculated_price_action"}
            if owner_strategy == "QUICK" else {"approved_for_delivery"}
        )
        or risk_assessment.get("execution_enabled") is not False
        or not isinstance(risk_assessment.get("checks"), dict)
        or not risk_assessment["checks"]
        or not all(value is True for value in risk_assessment["checks"].values())
        or not approval_ref
        or len(approval_ref) > 160
    ):
        raise ValueError("A complete approved delivery-risk assessment is required.")
    binding = get_profile_broker(profile_id)
    bridge = get_bridge_status(profile_id)
    if not binding.get("broker") or not binding.get("account_id"):
        raise ValueError("A broker account must be bound to the profile.")
    if not _matching_terminal(binding, bridge):
        raise ValueError("MQL5 signal delivery requires a fresh authenticated terminal matching the selected broker account.")
    if setup.get("symbol") not in {"EURUSD", "XAUUSD"}:
        raise ValueError("Only EURUSD and XAUUSD can be delivered.")
    if setup.get("direction") not in {"BUY", "SELL"}:
        raise ValueError("Signal direction must be BUY or SELL.")
    if setup.get("status") not in {"PENDING", "ACTIVE"}:
        raise ValueError("Only pending or active research setups can be considered.")
    source = str(setup.get("source") or "")
    if not _source_matches_account(source, binding):
        raise ValueError("Setup market-data source does not match the selected MQL5 account.")
    expires_at = datetime.fromisoformat(str(setup["expires_at"]).replace("Z", "+00:00"))
    if expires_at.tzinfo is None:
        raise ValueError("Timezone-naive setups cannot be delivered.")
    expires_at = expires_at.astimezone(timezone.utc)
    if expires_at <= _now():
        raise ValueError("Expired setups cannot be delivered.")
    numeric = {}
    for field in ("entry_price", "stop_loss"):
        value = float(setup[field])
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{field} must be finite and positive.")
        numeric[field] = value
    direction = setup["direction"]
    if (direction == "BUY" and numeric["stop_loss"] >= numeric["entry_price"]) or (
        direction == "SELL" and numeric["stop_loss"] <= numeric["entry_price"]
    ):
        raise ValueError("Stop loss is on the wrong side of entry.")
    risk_distance = abs(numeric["entry_price"] - numeric["stop_loss"])
    previous_target = numeric["entry_price"]
    for field in ("target_1", "target_2", "target_3"):
        target = setup.get(field)
        if target is None:
            continue
        target = float(target)
        if not math.isfinite(target) or target <= 0:
            raise ValueError(f"{field} must be finite and positive.")
        if (direction == "BUY" and target <= numeric["entry_price"]) or (
            direction == "SELL" and target >= numeric["entry_price"]
        ):
            raise ValueError(f"{field} is on the wrong side of entry.")
        if (direction == "BUY" and target <= previous_target) or (
            direction == "SELL" and target >= previous_target
        ):
            raise ValueError(f"{field} is not progressively beyond the previous target.")
        reward_distance = abs(target - numeric["entry_price"])
        if reward_distance + max(1e-12, risk_distance * 1e-9) < risk_distance:
            raise ValueError(f"{field} offers less than 1R reward.")
        previous_target = target
    now = _now().isoformat()
    signal_id = uuid.uuid4().hex
    with get_connection() as db:
        db.execute("""
            INSERT OR IGNORE INTO live_bridge_signals (
                signal_id, profile_id, owner_strategy, broker, account_id, server_name,
                setup_id, approval_ref, risk_assessment_json, symbol, direction, timeframe, entry_price, stop_loss,
                target_1, target_2, target_3, score, strategy_name,
                strategy_version, candle_timestamp, expires_at, state,
                created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            signal_id, profile_id, owner_strategy, binding["broker"], str(binding["account_id"]),
            str(bridge.get("server") or ""), str(setup["id"]), approval_ref,
            json.dumps(risk_assessment, sort_keys=True),
            setup["symbol"], direction,
            str(setup["timeframe"]), numeric["entry_price"], numeric["stop_loss"],
            setup.get("target_1"), setup.get("target_2"), setup.get("target_3"),
            int(setup.get("score") or 0), str(setup.get("strategy_name") or ""),
            str(setup.get("strategy_version") or ""),
            str(setup.get("candle_timestamp") or ""), expires_at.isoformat(),
            "QUEUED", now, now,
        ))
        row = db.execute(
            "SELECT * FROM live_bridge_signals WHERE profile_id=? AND setup_id=?",
            (profile_id, str(setup["id"])),
        ).fetchone()
    if row["owner_strategy"] != owner_strategy:
        raise ValueError("This setup is already assigned to a different execution strategy.")
    return dict(row)


def publish_research_scan_if_eligible(
    profile_id: str, scan_result: dict[str, Any], *, owner_strategy: str = "LONG"
) -> dict[str, Any]:
    """Run the strict research/context/feed gate, then publish one account-bound signal."""
    setup = scan_result.get("setup") if isinstance(scan_result, dict) else None
    context = scan_result.get("setup_context") if isinstance(scan_result, dict) else None
    if not isinstance(setup, dict) or not isinstance(context, dict):
        return {"status": "not_eligible", "reason": "A complete setup and context assessment are required."}

    binding = get_profile_broker(profile_id)
    bridge = get_bridge_status(profile_id)
    source_matches = _source_matches_account(setup.get("source"), binding)
    instrument = next(
        (item for item in bridge.get("instruments", []) if item.get("symbol") == setup.get("symbol")),
        None,
    )
    freshness = market_data_freshness(
        setup.get("candle_timestamp"), str(setup.get("timeframe") or "")
    )
    try:
        entry = float(setup.get("entry_price") or 0)
        atr = float(setup.get("atr") or 0)
        score = int(setup.get("score") or 0)
        stop = float(setup.get("stop_loss") or 0)
    except (TypeError, ValueError, OverflowError):
        return {"status": "not_eligible", "reason": "Setup prices, ATR or quality score are malformed."}
    checks = {
        "pending_directional_setup": setup.get("status") == "PENDING" and setup.get("direction") in {"BUY", "SELL"},
        "context_aligned": context.get("status") == "context_aligned",
        "quality_threshold": score >= MIN_SETUP_SCORE,
        "approved_instrument": setup.get("symbol") in {"EURUSD", "XAUUSD"},
        "matching_mql5_market_source": source_matches,
        "fresh_authenticated_matching_terminal": _matching_terminal(binding, bridge),
        "fresh_usable_symbol_quote": isinstance(instrument, dict) and instrument.get("quote_usable") is True,
        "fresh_closed_candle": freshness.get("status") == "fresh",
        "finite_entry_and_atr": math.isfinite(entry) and entry > 0 and math.isfinite(atr) and atr > 0,
        "volatility_within_limit": math.isfinite(entry) and entry > 0 and math.isfinite(atr) and atr > 0 and (atr / entry * 100) <= 2.0,
    }
    if isinstance(instrument, dict) and entry > 0 and atr > 0:
        bid = float(instrument.get("bid") or 0)
        ask = float(instrument.get("ask") or 0)
        midpoint = (bid + ask) / 2 if bid > 0 and ask >= bid else 0
        checks["entry_drift_within_half_atr"] = midpoint > 0 and abs(midpoint - entry) <= atr * 0.5
    else:
        checks["entry_drift_within_half_atr"] = False

    risk_distance = abs(entry - stop)
    checks["stop_geometry_within_atr_limit"] = (
        math.isfinite(stop) and stop > 0 and risk_distance > 0 and atr > 0
        and risk_distance <= atr * 2.5
        and ((setup.get("direction") == "BUY" and stop < entry)
             or (setup.get("direction") == "SELL" and stop > entry))
    )
    assessment = {
        "decision": "approved_for_delivery" if all(checks.values()) else "rejected",
        "checks": checks,
        "execution_enabled": False,
        "research_only": True,
        "context_status": context.get("status"),
        "feed_age_seconds": freshness.get("age_seconds"),
        "atr": atr,
        "risk_model": "ATR volatility, stop geometry and entry-drift gate; no position sizing or broker execution.",
    }
    if assessment["decision"] != "approved_for_delivery":
        return {
            "status": "not_eligible",
            "risk_assessment": assessment,
            "failed_checks": [name for name, passed in checks.items() if not passed],
        }

    approval_ref = "delivery-" + uuid.uuid4().hex
    signal = publish_approved_signal(
        profile_id,
        setup,
        risk_assessment=assessment,
        approval_ref=approval_ref,
        owner_strategy=owner_strategy,
    )
    return {"status": "published", "signal_id": signal["signal_id"], "risk_assessment": assessment}


def poll_signals(profile_id: str, *, limit: int = 10) -> dict[str, Any]:
    if limit < 1 or limit > 20:
        raise ValueError("Signal poll limit must be between 1 and 20.")
    binding = get_profile_broker(profile_id)
    bridge = get_bridge_status(profile_id)
    if not _matching_terminal(binding, bridge):
        raise ValueError("A fresh authenticated MT5 terminal matching the selected broker account is required for signal delivery.")

    now = _now().isoformat()
    with get_connection() as db:
        db.execute("""
            UPDATE live_bridge_signals SET state='EXPIRED', updated_at=?
            WHERE profile_id=? AND state IN ('QUEUED','DELIVERED') AND expires_at<=?
        """, (now, profile_id, now))
        candidates = db.execute("""
            SELECT * FROM live_bridge_signals
            WHERE profile_id=? AND state IN ('QUEUED','DELIVERED')
              AND expires_at>? ORDER BY created_at ASC LIMIT ?
        """, (profile_id, now, limit)).fetchall()

    signals = []
    for row in candidates:
        item = dict(row)
        rejection_reason = ""
        owner_strategy = str(item.get("owner_strategy") or "").upper()
        if owner_strategy not in {"QUICK", "LONG"}:
            rejection_reason = "Signal has no valid strategy owner."
        elif owner_strategy == "LONG":
            lifecycle = get_setup_lifecycle(item["setup_id"])
            lifecycle_status = str((lifecycle or {}).get("status") or "").upper()
            if lifecycle_status not in {"PENDING", "ACTIVE"}:
                rejection_reason = (
                    "KITT Long setup lifecycle is missing or no longer eligible "
                    f"(status={lifecycle_status or 'MISSING'})."
                )
        if not rejection_reason:
            if item["broker"] != binding["broker"] or str(item["account_id"]) != str(binding["account_id"]):
                rejection_reason = "Profile broker/account binding changed after this signal was created."
            elif str(item.get("server_name") or "").casefold() != str(bridge.get("server") or "").strip().casefold():
                rejection_reason = "Profile MT5 server binding changed after this signal was created."

        readiness = assess_market_entry_readiness(item["symbol"], bridge, direction=item.get("direction"))
        if readiness.get("ready") is not True:
            # A scheduled closure, stale feed or incomplete recovery is a
            # temporary delivery hold, not a rejection of a valid setup.
            continue

        instrument = next(
            (value for value in bridge.get("instruments", [])
             if value.get("symbol") == item["symbol"]),
            None,
        )
        if not rejection_reason and isinstance(instrument, dict) and instrument.get("quote_usable") is True:
            bid = float(instrument.get("bid") or 0)
            ask = float(instrument.get("ask") or 0)
            if bid > 0 and ask >= bid:
                if item["direction"] == "BUY" and bid <= float(item["stop_loss"]):
                    rejection_reason = "Current bid has crossed the BUY setup stop-loss."
                elif item["direction"] == "SELL" and ask >= float(item["stop_loss"]):
                    rejection_reason = "Current ask has crossed the SELL setup stop-loss."
                else:
                    try:
                        atr = float(json.loads(item["risk_assessment_json"]).get("atr") or 0)
                    except (TypeError, ValueError, json.JSONDecodeError):
                        atr = 0
                    midpoint = (bid + ask) / 2
                    if atr <= 0 or abs(midpoint - float(item["entry_price"])) > atr * 0.5:
                        rejection_reason = "Current market price has moved beyond the approved entry-drift limit."

        if rejection_reason:
            with get_connection() as db:
                db.execute("""
                    UPDATE live_bridge_signals
                    SET state='REJECTED', acknowledgement=?, updated_at=?
                    WHERE signal_id=? AND profile_id=? AND state IN ('QUEUED','DELIVERED')
                """, (
                    json.dumps({
                        "outcome": "REJECTED",
                        "reason": rejection_reason,
                        "source": "KITT_PRE_DELIVERY_GUARD",
                    }),
                    now, item["signal_id"], profile_id,
                ))
            continue

        # A missing/stale quote is a temporary delivery blocker, not a permanent rejection.
        if not isinstance(instrument, dict) or instrument.get("quote_usable") is not True:
            continue

        with get_connection() as db:
            updated = db.execute("""
                UPDATE live_bridge_signals
                SET state='DELIVERED', delivery_count=delivery_count+1, updated_at=?
                WHERE signal_id=? AND profile_id=? AND state IN ('QUEUED','DELIVERED')
                  AND expires_at>?
            """, (now, item["signal_id"], profile_id, now)).rowcount
        if not updated:
            continue

        signals.append({
            "signal_id": item["signal_id"],
            "setup_id": item["setup_id"],
            "owner_strategy": item["owner_strategy"],
            "broker": item["broker"],
            "account_id": item["account_id"],
            "risk_approved": True,
            "symbol": item["symbol"],
            "direction": item["direction"],
            "timeframe": item["timeframe"],
            "entry_price": item["entry_price"],
            "stop_loss": item["stop_loss"],
            "target_1": item["target_1"],
            "target_2": item["target_2"],
            "target_3": item["target_3"],
            "score": item["score"],
            "strategy_name": item["strategy_name"],
            "strategy_version": item["strategy_version"],
            "candle_timestamp": item["candle_timestamp"],
            "expires_at": item["expires_at"],
            "state": "DELIVERED",
            "delivery_count": int(item["delivery_count"]) + 1,
        })

    return {
        "status": "success",
        "profile_id": profile_id,
        "signals": signals,
        "count": len(signals),
        "order_submission_enabled": False,
    }


def acknowledge_signal(
    profile_id: str, signal_id: str, *, outcome: str, reason: str = ""
) -> dict[str, Any]:
    if outcome not in ACK_STATES:
        raise ValueError("Acknowledgement outcome must be RECEIVED or REJECTED.")
    if len(reason) > 240:
        raise ValueError("Acknowledgement reason is too long.")
    now = _now().isoformat()
    state = "ACKNOWLEDGED" if outcome == "RECEIVED" else "REJECTED"
    with get_connection() as db:
        row = db.execute(
            "SELECT * FROM live_bridge_signals WHERE profile_id=? AND signal_id=?",
            (profile_id, signal_id),
        ).fetchone()
        if row is None:
            raise ValueError("Signal does not exist for this profile.")
        binding = get_profile_broker(profile_id)
        bridge = get_bridge_status(profile_id)
        if (
            row["broker"] != binding.get("broker")
            or str(row["account_id"]) != str(binding.get("account_id") or "")
            or str(row["server_name"] or "").casefold() != str(bridge.get("server") or "").casefold()
        ):
            raise ValueError("Signal belongs to a different broker/account/server binding.")
        if not _matching_terminal(binding, bridge):
            raise ValueError("A fresh authenticated MT5 terminal matching the selected broker account is required to acknowledge signals.")
        if row["state"] in {"ACKNOWLEDGED", "REJECTED", "EXPIRED"}:
            if row["state"] == state:
                return {"signal_id": signal_id, "state": row["state"], "idempotent": True}
            raise ValueError("Signal is already in a terminal state.")
        if row["state"] != "DELIVERED":
            raise ValueError("Signal must be delivered before it can be acknowledged.")
        if row["expires_at"] <= now:
            db.execute(
                "UPDATE live_bridge_signals SET state='EXPIRED', updated_at=? WHERE signal_id=?",
                (now, signal_id),
            )
            return {"signal_id": signal_id, "state": "EXPIRED", "idempotent": False}
        db.execute("""
            UPDATE live_bridge_signals SET state=?, acknowledgement=?, updated_at=?
            WHERE signal_id=?
        """, (state, json.dumps({"outcome": outcome, "reason": reason}), now, signal_id))
    return {"signal_id": signal_id, "state": state, "idempotent": False}

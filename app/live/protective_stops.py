"""MT5 protective-stop auditing and conservative recovery for owned positions.

The monitor never invents a stop. It can only queue a MODIFY that restores the
original stop recorded on a uniquely matched, executed KITT OPEN command.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

from app.db.database import get_connection
from app.live.accounts import get_profile_broker
from app.live.bridge import get_bridge_status
from app.live.execution_commands import (
    _position_management_terminal,
    queue_demo_position_management,
    queue_long_position_management,
)


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _owner_for_position(db, profile_id: str, binding: dict[str, Any],
                        bridge: dict[str, Any], position: dict[str, Any]) -> dict[str, Any] | None:
    magic = position.get("magic")
    comment = str(position.get("comment") or "")
    if isinstance(magic, bool) or not isinstance(magic, int) or magic <= 0 or not comment:
        return None

    matches: list[dict[str, Any]] = []
    for table, strategy, account_column, tag_prefix in (
        ("quick_session_execution_ownership", "QUICK", "broker_account_id", "KQ"),
        ("long_trading_account_ownership", "LONG", "broker_account_id", "KL"),
    ):
        exists = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        if exists is None:
            continue
        rows = db.execute(
            f"""SELECT * FROM {table}
                WHERE profile_id=? AND broker=? AND {account_column}=?
                  AND lower(server_name)=lower(?) AND magic_number=?""",
            (profile_id, binding["broker"], str(binding["account_id"]),
             str(bridge["server"]), magic),
        ).fetchall()
        for row in rows:
            record = dict(row)
            tag = str(record.get("comment_tag") or "")
            if tag.startswith(tag_prefix) and (
                comment == tag or comment.startswith(tag + ":")
            ):
                matches.append({
                    "strategy": strategy,
                    "long_account_id": tag if strategy == "LONG" else None,
                    "quick_session_id": record.get("session_id") if strategy == "QUICK" else None,
                    "magic": magic,
                    "comment": comment,
                    "ownership_record": record,
                })
    if len(matches) > 1:
        raise ValueError("Protective-stop ownership is ambiguous across KITT strategies.")
    return matches[0] if matches else None


def _original_open_command(db, profile_id: str, binding: dict[str, Any],
                           bridge: dict[str, Any], position: dict[str, Any],
                           owner: dict[str, Any]) -> dict[str, Any] | None:
    rows = db.execute("""
        SELECT * FROM mt5_execution_commands
        WHERE profile_id=? AND broker=? AND account_id=?
          AND lower(server_name)=lower(?) AND command_type='OPEN'
          AND owner_strategy=? AND long_account_id IS ? AND quick_session_id IS ?
          AND position_magic=? AND position_comment=?
          AND symbol=? AND direction=? AND state='EXECUTED'
        ORDER BY created_at DESC LIMIT 2
    """, (
        profile_id, binding["broker"], str(binding["account_id"]),
        str(bridge["server"]), owner["strategy"], owner["long_account_id"],
        owner["quick_session_id"], owner["magic"], owner["comment"],
        position.get("symbol"), position.get("direction"),
    )).fetchall()
    if len(rows) != 1:
        return None
    return dict(rows[0])


def _recent_terminal_repair(db, profile_id: str, binding: dict[str, Any],
                            bridge: dict[str, Any], position: dict[str, Any],
                            owner: dict[str, Any], stop_loss: float,
                            take_profit: float) -> dict[str, Any] | None:
    """Avoid retry storms while a terminal acknowledgement and position snapshot converge."""
    row = db.execute("""
        SELECT command_id, state, updated_at, result_json
        FROM mt5_execution_commands
        WHERE profile_id=? AND broker=? AND account_id=?
          AND lower(server_name)=lower(?) AND command_type='MODIFY'
          AND owner_strategy=? AND long_account_id IS ? AND quick_session_id IS ?
          AND position_identifier=?
          AND position_magic=? AND position_comment=?
          AND stop_loss=? AND take_profit=?
          AND state IN ('REJECTED','EXECUTED')
        ORDER BY updated_at DESC LIMIT 1
    """, (
        profile_id, binding["broker"], str(binding["account_id"]),
        str(bridge["server"]), owner["strategy"], owner["long_account_id"],
        owner["quick_session_id"], str(position.get("position_id") or ""),
        owner["magic"], owner["comment"],
        stop_loss, take_profit,
    )).fetchone()
    if row is None:
        return None
    try:
        updated = datetime.fromisoformat(str(row["updated_at"]).replace("Z", "+00:00"))
        if updated.tzinfo is None:
            return None
        age = (datetime.now(timezone.utc) - updated.astimezone(timezone.utc)).total_seconds()
    except (TypeError, ValueError, OverflowError):
        return None
    if age < 0 or age >= 60:
        return None
    return dict(row)


def audit_protective_stops(profile_id: str, *, bridge: dict[str, Any] | None = None,
                           binding: dict[str, Any] | None = None,
                           repair_owned_positions: bool = True) -> dict[str, Any]:
    """Audit every supported MT5 position and queue only provable stop restoration.

    Manual positions and KITT positions without a unique executed OPEN record
    are reported, never modified. Position management is allowed after Live
    entry disarm, but only through the existing matching-terminal safety gate.
    """
    snapshot = bridge if bridge is not None else get_bridge_status(profile_id)
    if (
        not isinstance(snapshot, dict)
        or snapshot.get("connected") is not True
        or snapshot.get("authenticated") is not True
        or snapshot.get("account_snapshot_usable") is not True
        or snapshot.get("positions_snapshot_present") is not True
        or snapshot.get("positions_truncated") is not False
        or not isinstance(snapshot.get("positions"), list)
    ):
        return {
            "status": "blocked",
            "complete": False,
            "positions_checked": 0,
            "protected_count": 0,
            "unprotected_count": 0,
            "repair_queued_count": 0,
            "blockers": ["COMPLETE_AUTHENTICATED_MT5_POSITION_SNAPSHOT_REQUIRED"],
            "findings": [],
            "order_submission_enabled": False,
        }

    binding = binding if isinstance(binding, dict) else get_profile_broker(profile_id)
    if (
        snapshot.get("broker") != binding.get("broker")
        or str(snapshot.get("account_id") or "") != str(binding.get("account_id") or "")
        or str(snapshot.get("server") or "").casefold()
        != str(binding.get("server_name") or "").casefold()
    ):
        return {
            "status": "blocked", "complete": False, "positions_checked": 0,
            "protected_count": 0, "unprotected_count": 0,
            "repair_queued_count": 0,
            "blockers": ["MT5_ACCOUNT_BINDING_MISMATCH"],
            "findings": [], "order_submission_enabled": False,
        }
    if not _position_management_terminal(profile_id, binding, snapshot):
        return {
            "status": "blocked", "complete": False, "positions_checked": 0,
            "protected_count": 0, "unprotected_count": 0,
            "repair_queued_count": 0,
            "blockers": ["MATCHING_MT5_POSITION_MANAGEMENT_TERMINAL_REQUIRED"],
            "findings": [], "order_submission_enabled": False,
        }

    instruments = {
        str(item.get("symbol") or ""): item
        for item in snapshot.get("instruments", []) if isinstance(item, dict)
    }
    findings: list[dict[str, Any]] = []
    protected = 0
    unprotected = 0
    repair_queued = 0
    with get_connection() as db:
        for position in snapshot["positions"]:
            if not isinstance(position, dict):
                findings.append({
                    "status": "POSITION_SNAPSHOT_MALFORMED",
                    "repair": "NOT_ATTEMPTED",
                })
                unprotected += 1
                continue
            ticket = str(position.get("ticket") or "")
            symbol = str(position.get("symbol") or "")
            direction = str(position.get("direction") or "").upper()
            entry = _number(position.get("price_open"))
            current = _number(position.get("price_current"))
            actual_sl = _number(position.get("stop_loss"))
            actual_tp = _number(position.get("take_profit"))
            instrument = instruments.get(symbol)
            tick_size = _number((instrument or {}).get("trade_tick_size"))
            if (
                not ticket or symbol not in {"EURUSD", "XAUUSD"}
                or direction not in {"BUY", "SELL"}
                or entry is None or entry <= 0 or current is None or current <= 0
                or instrument is None or tick_size is None or tick_size <= 0
            ):
                findings.append({
                    "ticket": ticket or None, "symbol": symbol or None,
                    "status": "POSITION_OR_CONTRACT_EVIDENCE_INVALID",
                    "repair": "NOT_ATTEMPTED",
                })
                unprotected += 1
                continue

            actual_side_valid = (
                actual_sl is not None and actual_sl > 0
                and (actual_sl < current if direction == "BUY" else actual_sl > current)
            )
            actual_tick_aligned = (
                actual_sl is not None and actual_sl > 0
                and abs(round(actual_sl / tick_size) * tick_size - actual_sl) <= tick_size * 0.01
            )
            actual_valid = actual_side_valid and actual_tick_aligned
            actual_tp_valid = (
                actual_tp is not None and actual_tp > 0
                and (actual_tp > current if direction == "BUY" else actual_tp < current)
                and abs(round(actual_tp / tick_size) * tick_size - actual_tp) <= tick_size * 0.01
            )
            owner = _owner_for_position(db, profile_id, binding, snapshot, position)
            original = (
                _original_open_command(db, profile_id, binding, snapshot, position, owner)
                if owner else None
            )
            original_sl = _number((original or {}).get("stop_loss"))
            original_tp = _number((original or {}).get("take_profit"))

            finding = {
                "ticket": ticket, "symbol": symbol,
                "status": (
                    "PROTECTED" if actual_valid and actual_tp_valid
                    else "STOP_MISSING" if not actual_valid and (actual_sl is None or actual_sl <= 0)
                    else "STOP_INVALID" if not actual_valid
                    else "TAKE_PROFIT_MISSING" if actual_tp is None or actual_tp <= 0
                    else "TAKE_PROFIT_INVALID"
                ),
                "stop_loss": actual_sl,
                "take_profit": actual_tp,
                "ownership": owner["strategy"] if owner else "UNVERIFIED",
                "repair": "NOT_ATTEMPTED",
            }

            if actual_valid and actual_tp_valid:
                if original is None or original_sl is None or original_sl <= 0 or original_tp is None or original_tp <= 0:
                    protected += 1
                    finding["status"] = "PROTECTED_ORIGINAL_LEVELS_UNVERIFIED" if owner else "PROTECTED"
                    findings.append(finding)
                    continue
                stop_weaker = (
                    actual_sl < original_sl - tick_size * 0.01
                    if direction == "BUY"
                    else actual_sl > original_sl + tick_size * 0.01
                )
                target_weaker = (
                    actual_tp < original_tp - tick_size * 0.01
                    if direction == "BUY"
                    else actual_tp > original_tp + tick_size * 0.01
                )
                if not stop_weaker and not target_weaker:
                    protected += 1
                    finding["status"] = (
                        "PROTECTED_TIGHTER_THAN_ORIGINAL"
                        if abs(actual_sl - original_sl) > tick_size * 0.01
                        or abs(actual_tp - original_tp) > tick_size * 0.01
                        else "PROTECTED"
                    )
                    findings.append(finding)
                    continue
                finding["status"] = "PROTECTIVE_LEVEL_WEAKENED"

            unprotected += 1
            if owner is None:
                finding["status"] = (
                    "MANUAL_OR_UNVERIFIED_POSITION_WITHOUT_VALID_STOP"
                    if not actual_valid
                    else "MANUAL_OR_UNVERIFIED_POSITION_WITHOUT_VALID_TAKE_PROFIT"
                    if not actual_tp_valid
                    else "PROTECTED"
                )
                if actual_valid and actual_tp_valid:
                    unprotected -= 1
                    protected += 1
                findings.append(finding)
                continue

            if original is None or original_sl is None or original_sl <= 0 or original_tp is None or original_tp <= 0:
                finding["status"] = "ORIGINAL_PROTECTIVE_LEVELS_UNVERIFIED"
                findings.append(finding)
                continue

            original_entry_levels_valid = (
                original_sl < entry and original_tp > entry
                if direction == "BUY"
                else original_sl > entry and original_tp < entry
            )
            original_stop_safe_now = (
                original_sl < current if direction == "BUY" else original_sl > current
            )
            stop_weaker = actual_valid and (
                actual_sl < original_sl - tick_size * 0.01
                if direction == "BUY"
                else actual_sl > original_sl + tick_size * 0.01
            )
            if not original_entry_levels_valid:
                finding["status"] = "ORIGINAL_PROTECTIVE_LEVELS_INVALID"
                findings.append(finding)
                continue
            if not actual_valid and not original_stop_safe_now:
                finding["status"] = "ORIGINAL_STOP_NO_LONGER_SAFE_TO_RESTORE"
                findings.append(finding)
                continue
            restore_sl = original_sl if not actual_valid or (stop_weaker and original_stop_safe_now) else actual_sl
            if (direction == "BUY" and restore_sl >= current) or (
                direction == "SELL" and restore_sl <= current
            ) or abs(round(restore_sl / tick_size) * tick_size - restore_sl) > tick_size * 0.01:
                finding["status"] = "NO_SAFE_PROTECTIVE_STOP_TO_APPLY"
                findings.append(finding)
                continue

            original_target_safe_now = (
                original_tp > current if direction == "BUY" else original_tp < current
            )
            target_weaker = actual_tp_valid and (
                actual_tp < original_tp - tick_size * 0.01
                if direction == "BUY"
                else actual_tp > original_tp + tick_size * 0.01
            )
            if not actual_tp_valid and not original_target_safe_now:
                finding["status"] = "ORIGINAL_TAKE_PROFIT_NO_LONGER_SAFE_TO_RESTORE"
                findings.append(finding)
                continue
            restore_tp = original_tp if not actual_tp_valid or (target_weaker and original_target_safe_now) else actual_tp
            if (direction == "BUY" and restore_tp <= current) or (
                direction == "SELL" and restore_tp >= current
            ) or abs(round(restore_tp / tick_size) * tick_size - restore_tp) > tick_size * 0.01:
                finding["status"] = "NO_SAFE_PROTECTIVE_TAKE_PROFIT_TO_APPLY"
                findings.append(finding)
                continue

            recent_terminal_repair = _recent_terminal_repair(
                db, profile_id, binding, snapshot, position, owner,
                restore_sl, restore_tp,
            )
            if recent_terminal_repair is not None:
                finding["repair"] = (
                    "AWAITING_POSITION_SNAPSHOT"
                    if recent_terminal_repair["state"] == "EXECUTED"
                    else "COOLDOWN_AFTER_REJECTION"
                )
                finding["last_command_id"] = recent_terminal_repair["command_id"]
                findings.append(finding)
                continue

            if repair_owned_positions:
                try:
                    if owner["strategy"] == "LONG":
                        command = queue_long_position_management(
                            profile_id, action="MODIFY", position_ticket=ticket,
                            stop_loss=restore_sl, take_profit=restore_tp,
                        )
                    else:
                        command = queue_demo_position_management(
                            profile_id, action="MODIFY", position_ticket=ticket,
                            position_identifier=str(position.get("position_id") or ""),
                            stop_loss=original_sl, take_profit=restore_tp,
                            owner_magic=owner["magic"],
                            owner_comment=owner["comment"],
                            owner_strategy="QUICK",
                        )
                    finding["repair"] = "QUEUED"
                    finding["command_id"] = command.get("command_id")
                    repair_queued += 1
                except (ValueError, RuntimeError) as error:
                    finding["repair"] = "BLOCKED"
                    finding["repair_reason"] = str(error)[:200]
            findings.append(finding)


    blockers = []
    if unprotected:
        blockers.append("POSITIONS_WITHOUT_VERIFIED_PROTECTIVE_LEVELS")
    if repair_queued:
        blockers.append("PROTECTIVE_STOP_REPAIR_PENDING_BROKER_CONFIRMATION")
    return {
        "status": "clear" if not blockers else "attention_required",
        "complete": True,
        "positions_checked": len(snapshot["positions"]),
        "protected_count": protected,
        "unprotected_count": unprotected,
        "repair_queued_count": repair_queued,
        "blockers": blockers,
        "findings": findings,
        "order_submission_enabled": False,
    }

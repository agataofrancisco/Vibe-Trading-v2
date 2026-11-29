"""Durable cTrader execution projection; callers own the SQLite transaction."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from typing import Any

from backend.services.order_lifecycle import OrderState

_SCHEMA = """CREATE TABLE IF NOT EXISTS ctrader_lifecycle_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    intent_id INTEGER NOT NULL REFERENCES order_intents(id),
    event_key TEXT NOT NULL,
    from_state TEXT,
    to_state TEXT NOT NULL,
    applied INTEGER NOT NULL CHECK(applied IN (0, 1)),
    observed_at TEXT NOT NULL,
    details_json TEXT NOT NULL,
    UNIQUE(intent_id, event_key)
)"""
_NEXT = {
    "CREATED": {"VALIDATED", "REJECTED", "CANCELLED"},
    "VALIDATED": {"RESERVED", "CANCELLED", "REJECTED"},
    "RESERVED": {"DISPATCHED", "CANCELLED", "UNKNOWN"},
    "DISPATCHED": {"ACKNOWLEDGED", "UNKNOWN", "REJECTED", "CANCELLED", "EXPIRED"},
    "ACKNOWLEDGED": {"PARTIALLY_FILLED", "FILLED", "UNKNOWN", "REJECTED", "CANCELLED", "EXPIRED"},
    "PARTIALLY_FILLED": {"PARTIALLY_FILLED", "FILLED", "UNKNOWN", "PROTECTION_FAILED", "CLOSED"},
    "FILLED": {"PROTECTION_VERIFIED", "PROTECTION_FAILED", "CLOSED"},
    "PROTECTION_VERIFIED": {"MANAGED", "PROTECTION_FAILED", "CLOSED"},
    "MANAGED": {"PROTECTION_FAILED", "CLOSED"},
    "PROTECTION_FAILED": {"PROTECTION_VERIFIED", "CLOSED", "RECOVERY_REQUIRED"},
    "UNKNOWN": {"RECOVERY_REQUIRED"},
    "RECOVERY_REQUIRED": {"ACKNOWLEDGED", "PARTIALLY_FILLED", "FILLED", "REJECTED", "CANCELLED", "EXPIRED", "CLOSED"},
    "CLOSED": {"SETTLED"},
}


def init_lifecycle(db: sqlite3.Connection) -> None:
    db.execute(_SCHEMA)
    db.execute("CREATE INDEX IF NOT EXISTS ix_ctrader_lifecycle_intent ON ctrader_lifecycle_events(intent_id, id)")


def current_state(db: sqlite3.Connection, intent_id: int) -> str | None:
    row = db.execute(
        "SELECT to_state FROM ctrader_lifecycle_events WHERE intent_id=? AND applied=1 ORDER BY id DESC LIMIT 1",
        (intent_id,),
    ).fetchone()
    return str(row[0]) if row else None


def append_transition(
    db: sqlite3.Connection, intent_id: int, target: str, *, event_key: str, evidence: dict[str, Any],
) -> bool:
    """Persist rejected/reordered transitions for audit without moving the projection."""
    OrderState(target)
    previous = current_state(db, intent_id)
    allowed = target == "CREATED" if previous is None else target in _NEXT.get(previous, set())
    cursor = db.execute(
        """INSERT OR IGNORE INTO ctrader_lifecycle_events
           (intent_id,event_key,from_state,to_state,applied,observed_at,details_json)
           VALUES(?,?,?,?,?,?,?)""",
        (intent_id, event_key, previous, target, int(allowed),
         datetime.now(UTC).isoformat(), json.dumps(evidence, sort_keys=True, default=str)),
    )
    return cursor.rowcount == 1 and allowed


def project_intent_update(db: sqlite3.Connection, intent_id: int, details: dict, reason: str) -> None:
    scope = details.get("dispatch_scope")
    if not scope:
        return
    order = details.get("broker_order") or {}
    key = str(details.get("client_msg_id") or intent_id)
    evidence = {"scope": scope, "clientOrderId": key, "reason": reason, "broker_order": order}
    def advance(target: str, suffix: str | None = None) -> None:
        append_transition(db, intent_id, target, event_key=f"{key}:{suffix or target}", evidence=evidence)

    if reason == "ctrader_order_submission_reserved":
        for target in ("CREATED", "VALIDATED", "RESERVED"):
            advance(target)
        return
    if reason == "ctrader_dispatch_started":
        advance("DISPATCHED")
        return
    if reason == "ctrader_recovery_closed":
        if current_state(db, intent_id) in {"RESERVED", "DISPATCHED", "ACKNOWLEDGED", "PARTIALLY_FILLED"}:
            advance("UNKNOWN", "closed_history_unknown")
            advance("RECOVERY_REQUIRED", "closed_history_recovery")
        if current_state(db, intent_id) == "RECOVERY_REQUIRED":
            advance("FILLED", "closed_history_fill")
        advance("CLOSED", "closed_history_closed")
        advance("SETTLED", "closed_history_settled")
        return
    if details.get("outcome_state") == "dispatch_cancelled" or reason in {"ACCOUNT_CHANGED", "ENVIRONMENT_CHANGED", "ACCOUNT_SWITCH_IN_PROGRESS",
                  "ACCOUNT_BINDING_UNKNOWN", "ACCOUNT_BINDING_UNVERIFIED",
                  "live_entry_blocked_before_dispatch", "ctrader_concurrent_submission_blocked"}:
        advance("CANCELLED")
        return
    if details.get("outcome_state") == "ambiguous_post_submit" and not details.get("ambiguity_resolved"):
        if current_state(db, intent_id) in {"DISPATCHED", "ACKNOWLEDGED", "PARTIALLY_FILLED", "RESERVED"}:
            advance("UNKNOWN")
            advance("RECOVERY_REQUIRED")
        return
    terminal = details.get("broker_terminal_state")
    if terminal in {"REJECTED", "CANCELLED", "EXPIRED"}:
        advance(terminal)
        return
    if int(order.get("position_id") or 0) <= 0:
        return
    state = current_state(db, intent_id)
    if state in {"DISPATCHED", "RECOVERY_REQUIRED"}:
        # A confirmed fill also proves the order was accepted.
        advance("ACKNOWLEDGED")
    if current_state(db, intent_id) in {"ACKNOWLEDGED", "PARTIALLY_FILLED", "RECOVERY_REQUIRED"}:
        target = "PARTIALLY_FILLED" if order.get("partial_fill") else "FILLED"
        advance(target, "fill:" + str(order.get("broker_deal_id") or order.get("position_id"))
                + ":" + target + ":" + str(order.get("quantity_lots")))
    if order.get("partial_fill"):
        return
    if order.get("protection_verified") is False:
        advance("PROTECTION_FAILED")
    if order.get("protection_verified") is True:
        advance("PROTECTION_VERIFIED")
        if details.get("opened_position_id"):
            advance("MANAGED")
    close = order.get("failsafe_close") or order.get("protective_close") or {}
    if close.get("status") == "closed" and close.get("verified") is True:
        advance("CLOSED")
        if (close.get("close_summary") or {}).get("exit_price") is not None:
            advance("SETTLED")


def record_position_settlement(db: sqlite3.Connection, position_id: int, *, settled: bool) -> None:
    # Match the immutable local tracker ID, never a naked broker position ID.
    rows = db.execute(
        "SELECT id,details_json FROM order_intents WHERE json_extract(details_json,'$.opened_position_id')=?",
        (position_id,),
    ).fetchall()
    for row in rows:
        details = json.loads(row[1])
        if not details.get("dispatch_scope"):
            continue
        intent_id = int(row[0])
        for target in (("CLOSED", "SETTLED") if settled else ("CLOSED",)):
            append_transition(db, intent_id, target, event_key=f"position:{position_id}:{target}",
                              evidence={"local_position_id": position_id, "broker_deal_confirmed": settled})


def record_execution_event(db: sqlite3.Connection, *, account_id: int, environment: str,
                           client_order_id: str, execution_type: str, payload: dict) -> bool:
    """Apply broker events by exact scoped clientOrderId; dedup even after restart."""
    rows = db.execute(
        """SELECT id,details_json FROM order_intents
           WHERE json_extract(details_json,'$.client_msg_id')=?
           AND json_extract(details_json,'$.dispatch_scope.account_id')=?
           AND json_extract(details_json,'$.dispatch_scope.account_type')=?""",
        (client_order_id, account_id, environment),
    ).fetchall()
    if len(rows) != 1:
        return False
    intent_id = int(rows[0][0])
    target = {"ORDER_ACCEPTED": "ACKNOWLEDGED", "ORDER_PARTIAL_FILL": "PARTIALLY_FILLED",
              "ORDER_FILLED": "FILLED", "ORDER_REJECTED": "REJECTED",
              "ORDER_CANCELLED": "CANCELLED", "ORDER_EXPIRED": "EXPIRED"}.get(execution_type)
    if target is None:
        return False
    order = payload.get("order") or {}
    deal = payload.get("deal") or {}
    if target in {"PARTIALLY_FILLED", "FILLED"} and not deal.get("dealId"):
        return False
    # Same broker deal is the same execution, even when transport repeats it.
    stable_id = deal.get("dealId") or order.get("orderId")
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
    event_key = f"broker:{account_id}:{environment}:{execution_type}:{stable_id or digest}"
    previous = current_state(db, intent_id)
    if target in {"FILLED", "PARTIALLY_FILLED"} and previous in {"DISPATCHED", "RECOVERY_REQUIRED"}:
        append_transition(db, intent_id, "ACKNOWLEDGED", event_key=event_key + ":implied_ack", evidence=payload)
    return append_transition(db, intent_id, target, event_key=event_key, evidence=payload)



def lifecycle_status(db: sqlite3.Connection) -> dict:
    rows = db.execute(
        """SELECT e.to_state, COUNT(*) FROM ctrader_lifecycle_events e
           WHERE e.applied=1 AND e.id=(SELECT MAX(x.id) FROM ctrader_lifecycle_events x
                                     WHERE x.intent_id=e.intent_id AND x.applied=1)
           GROUP BY e.to_state"""
    ).fetchall()
    counts = {str(row[0]): int(row[1]) for row in rows}
    return {"state_counts": counts, "recovery_required": sum(counts.get(k, 0) for k in
             ("RESERVED", "DISPATCHED", "ACKNOWLEDGED", "PARTIALLY_FILLED", "UNKNOWN",
              "RECOVERY_REQUIRED", "PROTECTION_FAILED", "FILLED"))}



def record_tracker_protection(db: sqlite3.Connection, position_id: int, *, scope: dict, verified: bool,
                              evidence: dict) -> None:
    rows = db.execute(
        "SELECT id,details_json FROM order_intents WHERE json_extract(details_json,'$.opened_position_id')=?",
        (position_id,),
    ).fetchall()
    for row in rows:
        details = json.loads(row[1])
        if details.get("dispatch_scope") != scope:
            continue
        intent_id = int(row[0])
        last = db.execute(
            "SELECT id,to_state FROM ctrader_lifecycle_events WHERE intent_id=? AND applied=1 ORDER BY id DESC LIMIT 1",
            (intent_id,),
        ).fetchone()
        if last is None or last[1] in {"CLOSED", "SETTLED", "REJECTED", "CANCELLED", "EXPIRED"}:
            continue
        if not verified and last[1] in {"FILLED", "PROTECTION_VERIFIED", "MANAGED"}:
            append_transition(db, intent_id, "PROTECTION_FAILED", event_key=f"protection-failed:{last[0]}",
                              evidence=evidence)
        elif verified and last[1] in {"FILLED", "PROTECTION_FAILED"}:
            if append_transition(db, intent_id, "PROTECTION_VERIFIED", event_key=f"protection-restored:{last[0]}",
                                 evidence=evidence):
                append_transition(db, intent_id, "MANAGED", event_key=f"managed-after-protection:{last[0]}",
                                  evidence=evidence)

"""Reconcile persisted cTrader submission evidence without automatic resubmission."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from math import isfinite

from backend.services.broker import get_broker_status
from backend.storage.repositories import (
    list_unresolved_ctrader_intents, update_order_intent_status,
)


def scope_for(status) -> dict:
    return {"account_id": status.account_id, "account_type": status.account_type,
            "active_host_type": status.active_host_type}


def matching_position(intent, rows):
    """Only the broker-persisted label, symbol and direction can prove identity."""
    key = intent.details.get("client_msg_id")
    if not key:
        return None
    expected_side = {"long": "buy", "short": "sell"}.get(intent.direction)
    matches = []
    for row in rows:
        if row.get("client_order_label") != key:
            continue
        if str(row.get("symbol") or "").upper() != intent.symbol.upper() or row.get("direction") != expected_side:
            continue
        try:
            quantity, requested = float(row["volume_lots"]), float(intent.quantity)
            if not (isfinite(quantity) and isfinite(requested) and 0 < quantity <= requested + 1e-8):
                continue
            if int(row["position_id"]) <= 0 or float(row["entry_price"]) <= 0:
                continue
        except (KeyError, TypeError, ValueError):
            continue
        matches.append(row)
    return matches[0] if len(matches) == 1 else None


def terminal_order_state(order):
    """A terminal order with any executed volume is not a no-fill outcome."""
    try:
        if int(getattr(order, "executedVolume", 0) or 0) != 0:
            return None
        field = order.DESCRIPTOR.fields_by_name["orderStatus"]
        name = field.enum_type.values_by_number[int(order.orderStatus)].name
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    return {"ORDER_STATUS_REJECTED": "REJECTED", "ORDER_STATUS_CANCELLED": "CANCELLED",
            "ORDER_STATUS_EXPIRED": "EXPIRED"}.get(name)


def reconcile_pending_submissions(status, rows, *, order_history=None) -> None:
    if not status.execution_ready or not status.account_id or status.account_type not in {"demo", "live"}:
        return
    scope = scope_for(status)
    for intent in list_unresolved_ctrader_intents():
        details = intent.details
        if details.get("dispatch_scope") != scope:
            continue
        match = matching_position(intent, rows)
        if match is not None:
            quantity = float(match["volume_lots"])
            partial = quantity + 1e-8 < float(intent.quantity)
            order = {"status": "executed_reconciled", "account_id": status.account_id,
                     "account_type": status.account_type, "symbol": intent.symbol,
                     "direction": intent.direction, "position_id": int(match["position_id"]),
                     "quantity_lots": quantity, "entry_price": float(match["entry_price"]),
                     "partial_fill": partial, "client_msg_id": details["client_msg_id"],
                     "reconciled_from_broker": True}
            old = details.get("broker_order") or {}
            if old.get("position_id") == order["position_id"] and old.get("quantity_lots") == quantity:
                continue
            if old.get("position_id") and old["position_id"] != order["position_id"]:
                continue
            if scope_for(get_broker_status()) != scope:
                return
            update_order_intent_status(
                intent.id, intent.status,
                {"broker_order": order,
                 "outcome_state": "partial_fill_pending" if partial else "broker_confirmed_tracking_pending",
                 "broker_position_confirmed": True, "ambiguity_resolved": not partial,
                 "tracking_retained": True, "automatic_retry": False, "retryable": False},
                reason="ctrader_recovery_handoff",
            )
            continue
        # Empty position inventory never resolves an intent. Query exact broker
        # order history only for unresolved submissions without observed exposure.
        if details.get("broker_position_confirmed") or not details.get("client_msg_id"):
            continue
        if order_history is None:
            import backend.ctrader_client as ctd
            query = ctd.get_account_orders
        else:
            query = order_history
        created = intent.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=UTC)
        start = int((created - timedelta(minutes=2)).timestamp() * 1000)
        end = int(min(datetime.now(UTC), created + timedelta(days=1)).timestamp() * 1000)
        try:
            orders = query(from_timestamp=start, to_timestamp=end)
        except Exception:
            continue
        if scope_for(get_broker_status()) != scope:
            return
        exact = [order for order in orders if getattr(order, "clientOrderId", None) == details["client_msg_id"]]
        if len(exact) != 1:
            continue
        terminal = terminal_order_state(exact[0])
        if terminal:
            update_order_intent_status(
                intent.id, "failed",
                {"outcome_state": "broker_terminal_no_fill", "broker_terminal_state": terminal,
                 "broker_order_id": int(exact[0].orderId), "ambiguity_resolved": True,
                 "tracking_retained": False, "automatic_retry": False, "retryable": False},
                reason="ctrader_recovery_terminal",
            )


def mark_recovery_protected(position, protection, status) -> None:
    if protection.get("verified") is not True:
        return
    scope = scope_for(status)
    for intent in list_unresolved_ctrader_intents():
        details = intent.details
        order = details.get("broker_order") or {}
        if details.get("dispatch_scope") != scope or order.get("position_id") != position.broker_position_id:
            continue
        if order.get("partial_fill"):
            # Partial fill remains a global entry block until broker proves the
            # complete order or the operator resolves the unfilled remainder.
            continue
        update_order_intent_status(
            intent.id, "executed" if intent.status == "accepted" else "failed",
            {"broker_order": {**order, "protection": protection, "protection_verified": True},
             "opened_position_id": position.id, "outcome_state": "executed_recovered",
             "ambiguity_resolved": True, "tracking_retained": True, "automatic_retry": False},
            reason="ctrader_recovery_protected",
        )

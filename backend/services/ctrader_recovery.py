"""Reconcile persisted cTrader submission evidence without automatic resubmission."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from math import isfinite

from backend.services.broker import get_broker_status, get_broker_account_snapshot, get_account_trade_history
from backend.storage.db import get_db
from backend.storage.ctrader_lifecycle import record_tracker_protection
from backend.storage.repositories import (
    list_unresolved_ctrader_intents, update_order_intent_status, recover_closed_broker_position,
    list_paper_positions,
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


def _history_window(intent):
    created = intent.created_at
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    return created - timedelta(minutes=2), min(datetime.now(UTC), created + timedelta(days=1))


def _query_orders(intent, order_history):
    if order_history is None:
        import backend.ctrader_client as ctd
        order_history = ctd.get_account_orders
    start, end = _history_window(intent)
    return [order for order in order_history(from_timestamp=int(start.timestamp()*1000),
                                            to_timestamp=int(end.timestamp()*1000))
            if getattr(order, "clientOrderId", None) == intent.details.get("client_msg_id")]


def _terminal_partial(order, quantity):
    """Cancelled remainder can be managed only if actual executed volume is proven."""
    try:
        import backend.ctrader_client as ctd
        field = order.DESCRIPTOR.fields_by_name["orderStatus"]
        name = field.enum_type.values_by_number[int(order.orderStatus)].name
        executed = ctd.protocol_volume_to_lots(int(order.tradeData.symbolId), int(order.executedVolume))
        return (name in {"ORDER_STATUS_CANCELLED", "ORDER_STATUS_EXPIRED", "ORDER_STATUS_FILLED"}
                and abs(float(executed) - quantity) <= 1e-8)
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def _recover_closed_intent(intent, scope, rows):
    start, end = _history_window(intent)
    # Deal history can extend beyond the original order lookup window.
    try:
        candidates = get_account_trade_history(from_time=start, to_time=min(datetime.now(UTC), start+timedelta(days=7)))
        snapshot = get_broker_account_snapshot()
    except Exception:
        return False
    if scope_for(get_broker_status()) != scope or not snapshot.verified or snapshot.account_id != scope["account_id"]:
        return False
    active_ids = {int(row.get("position_id") or 0) for row in rows}
    matches = [row for row in candidates if row.get("client_order_id") == intent.details.get("client_msg_id")
               and row.get("symbol") == intent.symbol and row.get("direction") == intent.direction]
    if len(matches) != 1:
        return False
    row = matches[0]
    position_id = int(row.get("broker_position_id") or 0)
    if position_id <= 0 or position_id in active_ids:
        return False
    deals = row.get("deals") or []
    quantity = sum(float(deal.get("closed_volume_lots") or 0) for deal in deals)
    if not deals or quantity <= 0 or quantity > float(intent.quantity) + 1e-8:
        return False
    if any(int(deal.get("deal_id") or 0) <= 0 for deal in deals):
        return False
    if len({deal["deal_id"] for deal in deals}) != len(deals):
        return False
    # A partial close plus a still-pending opening remainder is not terminal.
    if abs(quantity - float(intent.quantity)) > 1e-8:
        return False
    # Legacy position rows are not account-scoped. Refuse to attach an existing
    # broker ID unless it is already linked to this exact durable intent.
    existing = [p for p in list_paper_positions() if p.broker_position_id == position_id]
    if existing and (len(existing) != 1 or existing[0].id != intent.details.get("opened_position_id")):
        return False
    position, _ = recover_closed_broker_position(
        broker_position_id=position_id, symbol=intent.symbol, timeframe=intent.timeframe,
        strategy=intent.strategy, direction=intent.direction, quantity=quantity,
        entry_price=float(row["entry_price"]), exit_price=float(row["exit_price"]),
        opened_at=row["opened_at"], closed_at=row["closed_at"],
        account_currency=str(snapshot.currency), deals=deals, stop_loss=intent.stop_loss,
        take_profit=intent.take_profit,
    )
    if position.broker_position_id != position_id or position.status != "closed":
        return False
    update_order_intent_status(
        intent.id, "failed",
        {"outcome_state": "closed_recovered", "opened_position_id": position.id,
         "ambiguity_resolved": True, "automatic_retry": False, "tracking_retained": False,
         "broker_order": {"position_id": position_id, "account_id": scope["account_id"],
                          "account_type": scope["account_type"], "client_msg_id": intent.details["client_msg_id"],
                          "quantity_lots": quantity, "deal_ids": [deal["deal_id"] for deal in deals]}},
        reason="ctrader_recovery_closed",
    )
    return True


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
            final_partial = False
            if partial:
                try:
                    exact = _query_orders(intent, order_history)
                    final_partial = len(exact) == 1 and _terminal_partial(exact[0], quantity)
                except Exception:
                    final_partial = False
            partial = partial and not final_partial
            order = {"status": "executed_reconciled", "account_id": status.account_id,
                     "account_type": status.account_type, "symbol": intent.symbol,
                     "direction": intent.direction, "position_id": int(match["position_id"]),
                     "quantity_lots": quantity, "entry_price": float(match["entry_price"]),
                     "partial_fill": partial, "terminal_partial_fill": final_partial,
                     "client_msg_id": details["client_msg_id"],
                     "reconciled_from_broker": True}
            old = details.get("broker_order") or {}
            if (old.get("position_id") == order["position_id"] and old.get("quantity_lots") == quantity
                    and bool(old.get("partial_fill")) == partial):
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
        if not details.get("client_msg_id"):
            continue
        try:
            exact = _query_orders(intent, order_history)
        except Exception:
            continue
        if scope_for(get_broker_status()) != scope:
            return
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
        elif order_history is None:
            _recover_closed_intent(intent, scope, rows)


def observe_tracker_protection(position, status, verified: bool, evidence: dict) -> None:
    with get_db() as db:
        record_tracker_protection(db, position.id, scope=scope_for(status), verified=verified, evidence=evidence)
        db.commit()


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
            # Preserve the canonical tracker link but retain the entry block.
            if details.get("opened_position_id") != position.id:
                update_order_intent_status(
                    intent.id, intent.status,
                    {"opened_position_id": position.id,
                     "broker_order": {**order, "protection": protection, "protection_verified": True}},
                    reason="ctrader_recovery_handoff",
                )
            continue
        update_order_intent_status(
            intent.id, "executed" if intent.status == "accepted" else "failed",
            {"broker_order": {**order, "protection": protection, "protection_verified": True},
             "opened_position_id": position.id, "outcome_state": "executed_recovered",
             "ambiguity_resolved": True, "tracking_retained": True, "automatic_retry": False},
            reason="ctrader_recovery_protected",
        )

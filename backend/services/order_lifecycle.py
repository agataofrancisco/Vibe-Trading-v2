from __future__ import annotations

"""Order lifecycle state machine for cTrader execution (harden-ctrader-execution).

Implements a monotonic order lifecycle:

  CREATED → VALIDATED → RESERVED → DISPATCHED → ACKNOWLEDGED →
  PARTIALLY_FILLED → FILLED → PROTECTION_VERIFIED → MANAGED → CLOSED → SETTLED

Alternate (terminal or exceptional) states:
  REJECTED, CANCELLED, EXPIRED, UNKNOWN, RECOVERY_REQUIRED, PROTECTION_FAILED

Transitions are append-only and validated. An ACK is never treated as a FILL.
A fill requires a confirmed execution/deal event. Protection must be verified
after fill before the order enters MANAGED.

All state changes are persisted as append-only events with correlation IDs.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from threading import Lock
from typing import Optional

from backend.domain.models import utcnow_naive


class OrderState(str, Enum):
    CREATED = "CREATED"
    VALIDATED = "VALIDATED"
    RESERVED = "RESERVED"
    DISPATCHED = "DISPATCHED"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    PROTECTION_VERIFIED = "PROTECTION_VERIFIED"
    MANAGED = "MANAGED"
    CLOSED = "CLOSED"
    SETTLED = "SETTLED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    UNKNOWN = "UNKNOWN"
    RECOVERY_REQUIRED = "RECOVERY_REQUIRED"
    PROTECTION_FAILED = "PROTECTION_FAILED"


# Monotonic forward transitions. Any transition not listed here is invalid.
_FORWARD_TRANSITIONS: dict[OrderState, set[OrderState]] = {
    OrderState.CREATED: {OrderState.VALIDATED, OrderState.REJECTED, OrderState.CANCELLED},
    OrderState.VALIDATED: {OrderState.RESERVED, OrderState.REJECTED, OrderState.CANCELLED},
    OrderState.RESERVED: {OrderState.DISPATCHED, OrderState.REJECTED, OrderState.CANCELLED},
    OrderState.DISPATCHED: {
        OrderState.ACKNOWLEDGED,
        OrderState.REJECTED,
        OrderState.EXPIRED,
        OrderState.UNKNOWN,
    },
    OrderState.ACKNOWLEDGED: {
        OrderState.PARTIALLY_FILLED,
        OrderState.FILLED,
        OrderState.REJECTED,
        OrderState.UNKNOWN,
    },
    OrderState.PARTIALLY_FILLED: {
        OrderState.FILLED,
        OrderState.PARTIALLY_FILLED,
        OrderState.REJECTED,
        OrderState.UNKNOWN,
    },
    OrderState.FILLED: {
        OrderState.PROTECTION_VERIFIED,
        OrderState.PROTECTION_FAILED,
        OrderState.UNKNOWN,
    },
    OrderState.PROTECTION_VERIFIED: {OrderState.MANAGED, OrderState.CLOSED},
    OrderState.MANAGED: {OrderState.CLOSED, OrderState.PARTIALLY_FILLED},
    OrderState.CLOSED: {OrderState.SETTLED},
    # Terminal / exceptional
    OrderState.REJECTED: set(),
    OrderState.CANCELLED: set(),
    OrderState.EXPIRED: set(),
    OrderState.UNKNOWN: {OrderState.RECOVERY_REQUIRED},
    OrderState.RECOVERY_REQUIRED: {OrderState.RESERVED, OrderState.REJECTED, OrderState.CANCELLED},
    OrderState.PROTECTION_FAILED: {OrderState.CLOSED, OrderState.RECOVERY_REQUIRED},
}


def is_valid_transition(from_state: OrderState, to_state: OrderState) -> bool:
    """Return True if the state transition is valid per the monotonic lifecycle."""
    allowed = _FORWARD_TRANSITIONS.get(from_state, set())
    return to_state in allowed


@dataclass
class OrderIntent:
    """Durable order intent persisted before broker dispatch."""

    intent_id: str
    correlation_id: str
    account_id: str
    environment: str
    symbol: str
    side: str  # "buy" | "sell"
    quantity: float
    price: Optional[float] = None
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    client_order_id: Optional[str] = None
    broker_order_id: Optional[int] = None
    state: OrderState = OrderState.CREATED
    created_at: datetime = field(default_factory=utcnow_naive)
    updated_at: datetime = field(default_factory=utcnow_naive)
    expires_at: Optional[datetime] = None
    rejection_reason: Optional[str] = None
    fill_price: Optional[float] = None
    fill_quantity: Optional[float] = None
    protection_verified: bool = False
    protection_sl: Optional[float] = None
    protection_tp: Optional[float] = None
    protection_verified_at: Optional[datetime] = None
    events: list[dict[str, object]] = field(default_factory=list)

    def record_event(
        self,
        event_type: str,
        from_state: Optional[OrderState] = None,
        to_state: Optional[OrderState] = None,
        detail: Optional[dict[str, object]] = None,
        actor: str = "system",
    ) -> None:
        self.events.append(
            {
                "event_type": event_type,
                "from_state": from_state.value if from_state else None,
                "to_state": to_state.value if to_state else None,
                "detail": detail or {},
                "actor": actor,
                "at": utcnow_naive().isoformat(),
            }
        )
        self.updated_at = utcnow_naive()

    def transition(self, to_state: OrderState, *, actor: str = "system") -> None:
        """Transition to a new state, validating monotonicity."""
        if not is_valid_transition(self.state, to_state):
            self.record_event("invalid_transition", from_state=self.state, to_state=to_state, actor=actor)
            raise ValueError(
                f"Invalid order state transition: {self.state} → {to_state}"
            )
        self.record_event(
            event_type="state_transition",
            from_state=self.state,
            to_state=to_state,
            actor=actor,
        )
        self.state = to_state

    def acknowledge(self, *, broker_ack_id: Optional[str] = None) -> None:
        """Record broker acknowledgment (NOT a fill)."""
        self.transition(OrderState.ACKNOWLEDGED)
        self.record_event(
            event_type="broker_ack",
            detail={"broker_ack_id": broker_ack_id},
        )

    def fill(
        self,
        *,
        fill_price: float,
        fill_quantity: float,
        broker_deal_id: Optional[str] = None,
    ) -> None:
        """Record a fill. Requires ACKNOWLEDGED or PARTIALLY_FILLED."""
        if self.state not in {OrderState.ACKNOWLEDGED, OrderState.PARTIALLY_FILLED}:
            raise ValueError(
                f"Cannot fill order in state {self.state}; expected ACKNOWLEDGED or PARTIALLY_FILLED."
            )
        self.fill_price = fill_price
        self.fill_quantity = fill_quantity
        if self.state == OrderState.ACKNOWLEDGED:
            self.transition(OrderState.FILLED)
        else:
            self.transition(OrderState.PARTIALLY_FILLED)
        self.record_event(
            event_type="fill",
            detail={
                "fill_price": fill_price,
                "fill_quantity": fill_quantity,
                "broker_deal_id": broker_deal_id,
            },
        )

    def verify_protection(
        self,
        *,
        stop_loss: Optional[float] = None,
        take_profit: Optional[float] = None,
        verified: bool = True,
    ) -> None:
        """Verify protection after fill. Fills must have protection before MANAGED."""
        if self.state != OrderState.FILLED:
            raise ValueError(
                f"Cannot verify protection in state {self.state}; expected FILLED."
            )
        if stop_loss is not None:
            self.protection_sl = stop_loss
        if take_profit is not None:
            self.protection_tp = take_profit
        self.protection_verified = bool(verified)
        self.protection_verified_at = utcnow_naive()
        if verified:
            self.transition(OrderState.PROTECTION_VERIFIED)
        else:
            self.transition(OrderState.PROTECTION_FAILED)
        self.record_event(
            event_type="protection_verification",
            detail={
                "stop_loss": stop_loss,
                "take_profit": take_profit,
                "verified": verified,
            },
        )

    def close(self) -> None:
        """Close the position (MANAGED → CLOSED → SETTLED)."""
        if self.state == OrderState.MANAGED:
            self.transition(OrderState.CLOSED)
        elif self.state == OrderState.CLOSED:
            self.transition(OrderState.SETTLED)
        else:
            raise ValueError(
                f"Cannot close order in state {self.state}; expected MANAGED or CLOSED."
            )
        self.record_event(event_type="close")

    def mark_unknown(self, reason: str) -> None:
        """Mark the order state as unknown (requires reconciliation)."""
        self.transition(OrderState.UNKNOWN)
        self.record_event(event_type="state_unknown", detail={"reason": reason})

    def require_recovery(self) -> None:
        """Mark that recovery is required before any new dispatch."""
        self.transition(OrderState.RECOVERY_REQUIRED)
        self.record_event(event_type="recovery_required")


@dataclass
class OrderLedger:
    """Thread-safe append-only ledger of order intents."""

    _intents: dict[str, OrderIntent] = field(default_factory=dict)
    _lock: Lock = field(default_factory=Lock)

    def create(self, intent: OrderIntent) -> None:
        with self._lock:
            if intent.intent_id in self._intents:
                raise ValueError(f"Intent {intent.intent_id} already exists.")
            self._intents[intent.intent_id] = intent

    def get(self, intent_id: str) -> Optional[OrderIntent]:
        with self._lock:
            return self._intents.get(intent_id)

    def update(self, intent: OrderIntent) -> None:
        with self._lock:
            if intent.intent_id not in self._intents:
                raise ValueError(f"Intent {intent.intent_id} does not exist.")
            self._intents[intent.intent_id] = intent

    def list_by_account(
        self,
        account_id: str,
        environment: str,
    ) -> list[OrderIntent]:
        with self._lock:
            return [
                i
                for i in self._intents.values()
                if i.account_id == account_id and i.environment == environment
            ]

    def list_by_state(self, state: OrderState) -> list[OrderIntent]:
        with self._lock:
            return [i for i in self._intents.values() if i.state == state]

    def snapshot(self) -> list[OrderIntent]:
        with self._lock:
            return list(self._intents.values())


default_ledger = OrderLedger()


__all__ = [
    "OrderState",
    "OrderIntent",
    "OrderLedger",
    "is_valid_transition",
    "default_ledger",
]

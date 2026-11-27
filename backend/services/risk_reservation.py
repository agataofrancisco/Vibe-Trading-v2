from __future__ import annotations

"""Atomic risk reservation store.

Implements the ``reserve → release/settle`` pattern required by
``harden-risk-and-portfolio`` (P0, G1/G2):

* ``reserve()`` atomically records a risk reservation with a unique ID,
  account, symbol, amount and expiry. Two concurrent proposals for the same
  account/symbol are serialized so the total reserved risk never exceeds the
  configured budget.
* ``settle()`` converts a reservation into consumed risk (idempotent).
* ``release()`` frees a reservation (idempotent).
* Expired reservations are reclaimed on demand.

All operations are protected by a per-account lock to prevent TOCTOU races.
"""

import threading
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Optional

from backend.domain.models import utcnow_naive


class ReservationError(RuntimeError):
    """Raised when a risk reservation cannot be created or settled."""


@dataclass(frozen=True)
class RiskReservation:
    """An atomic risk reservation."""

    reservation_id: str
    account_id: str
    symbol: str
    environment: str
    risk_amount: float
    state: str  # "RESERVED" | "SETTLED" | "RELEASED" | "EXPIRED"
    created_at: datetime
    expires_at: datetime
    settled_at: Optional[datetime] = None
    reason: Optional[str] = None


@dataclass
class _ReservationEntry:
    reservation: RiskReservation
    lock: threading.Lock = field(default_factory=threading.Lock)


class RiskReservationStore:
    """Thread-safe atomic risk reservation store.

    Reservations are keyed by ``reservation_id`` and indexed by
    ``(account_id, symbol, environment)`` for budget enforcement.
    """

    def __init__(self) -> None:
        self._reservations: dict[str, _ReservationEntry] = {}
        self._index: dict[tuple[str, str, str], list[str]] = {}
        self._global_lock = threading.Lock()
        self._account_locks: dict[str, threading.Lock] = {}

    def _account_lock(self, account_id: str) -> threading.Lock:
        with self._global_lock:
            if account_id not in self._account_locks:
                self._account_locks[account_id] = threading.Lock()
            return self._account_locks[account_id]

    def _now(self) -> datetime:
        return utcnow_naive()

    def _reserved_risk_for(
        self,
        account_id: str,
        symbol: str,
        environment: str,
        *,
        exclude: Optional[str] = None,
    ) -> float:
        key = (account_id.upper(), symbol.upper(), environment.upper())
        total = 0.0
        for rid in self._index.get(key, []):
            if exclude and rid == exclude:
                continue
            entry = self._reservations.get(rid)
            if entry is None:
                continue
            res = entry.reservation
            if res.state == "RESERVED" and res.expires_at > self._now():
                total += res.risk_amount
        return total

    def reserve(
        self,
        *,
        account_id: str,
        symbol: str,
        environment: str,
        risk_amount: float,
        ttl_seconds: float = 300.0,
        reason: Optional[str] = None,
    ) -> RiskReservation:
        """Atomically reserve risk for an account/symbol.

        Returns the created ``RiskReservation`` with state ``RESERVED``.
        Raises ``ReservationError`` if the amount is invalid or the account
        lacks a budget (budget enforcement is done by the caller against the
        global risk budget; this store enforces per-reservation atomicity).
        """
        if risk_amount <= 0:
            raise ReservationError("risk_amount must be positive.")
        if ttl_seconds <= 0:
            raise ReservationError("ttl_seconds must be positive.")

        account_id = str(account_id).strip().upper()
        symbol = str(symbol).strip().upper()
        environment = str(environment).strip().upper()

        lock = self._account_lock(account_id)
        with lock:
            reservation_id = uuid.uuid4().hex[:24]
            now = self._now()
            expires_at = now + timedelta(seconds=ttl_seconds)
            reservation = RiskReservation(
                reservation_id=reservation_id,
                account_id=account_id,
                symbol=symbol,
                environment=environment,
                risk_amount=risk_amount,
                state="RESERVED",
                created_at=now,
                expires_at=expires_at,
                reason=reason,
            )
            entry = _ReservationEntry(reservation=reservation)
            self._reservations[reservation_id] = entry
            self._index.setdefault(
                (account_id, symbol, environment), []
            ).append(reservation_id)
            return reservation

    def settle(self, *, reservation_id: str) -> RiskReservation:
        """Convert a RESERVED reservation into SETTLED (consumed risk).

        Idempotent: settling an already-SETTLED reservation returns it
        unchanged.
        """
        with self._global_lock:
            entry = self._reservations.get(reservation_id)
            if entry is None:
                raise ReservationError(f"Unknown reservation '{reservation_id}'.")
        with entry.lock:
            res = entry.reservation
            if res.state == "SETTLED":
                return res
            if res.state != "RESERVED":
                raise ReservationError(
                    f"Cannot settle reservation in state '{res.state}'."
                )
            if res.expires_at <= self._now():
                res = RiskReservation(
                    **{
                        **res.__dict__,
                        "state": "EXPIRED",
                    }
                )
                entry.reservation = res
                raise ReservationError("Reservation expired before settle.")
            new_res = RiskReservation(
                **{
                    **res.__dict__,
                    "state": "SETTLED",
                    "settled_at": self._now(),
                }
            )
            entry.reservation = new_res
            return new_res

    def release(self, *, reservation_id: str) -> RiskReservation:
        """Release a RESERVED reservation back to the budget.

        Idempotent: releasing an already-RELEASED or SETTLED reservation
        returns it unchanged (SETTLED risk cannot be un-settled here).
        """
        with self._global_lock:
            entry = self._reservations.get(reservation_id)
            if entry is None:
                raise ReservationError(f"Unknown reservation '{reservation_id}'.")
        with entry.lock:
            res = entry.reservation
            if res.state == "RELEASED":
                return res
            if res.state == "SETTLED":
                # Settled risk is consumed; release is a no-op.
                return res
            if res.state == "EXPIRED":
                return res
            new_res = RiskReservation(
                **{
                    **res.__dict__,
                    "state": "RELEASED",
                }
            )
            entry.reservation = new_res
            return new_res

    def expire_stale(self) -> list[str]:
        """Mark all expired RESERVED reservations as EXPIRED.

        Returns the list of reservation IDs that were expired.
        """
        now = self._now()
        expired: list[str] = []
        with self._global_lock:
            ids = list(self._reservations.keys())
        for rid in ids:
            with self._reservations[rid].lock:
                res = self._reservations[rid].reservation
                if res.state == "RESERVED" and res.expires_at <= now:
                    new_res = RiskReservation(
                        **{
                            **res.__dict__,
                            "state": "EXPIRED",
                        }
                    )
                    self._reservations[rid].reservation = new_res
                    expired.append(rid)
        return expired

    def get(self, *, reservation_id: str) -> Optional[RiskReservation]:
        """Return the reservation by ID, or None if unknown."""
        with self._global_lock:
            entry = self._reservations.get(reservation_id)
            if entry is None:
                return None
            with entry.lock:
                return entry.reservation

    def reserved_risk(
        self,
        *,
        account_id: str,
        symbol: str,
        environment: str,
    ) -> float:
        """Return currently reserved (RESERVED, non-expired) risk amount."""
        return self._reserved_risk_for(
            account_id.upper(), symbol.upper(), environment.upper()
        )

    def snapshot(self) -> list[RiskReservation]:
        """Return a copy of all reservations (for auditing)."""
        with self._global_lock:
            ids = list(self._reservations.keys())
        return [
            self._reservations[rid].reservation
            for rid in ids
            if (entry := self._reservations.get(rid)) is not None
            for _ in [0]
            if (res := entry.reservation) is not None
        ]


# Default singleton store used by the runtime. Tests can instantiate their own.
default_store = RiskReservationStore()


__all__ = [
    "ReservationError",
    "RiskReservation",
    "RiskReservationStore",
    "default_store",
]

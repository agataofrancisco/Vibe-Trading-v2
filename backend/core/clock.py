"""Injected time source.

Every component that needs "now" receives a :class:`Clock` instead of calling
``datetime.now()``. Runtime uses :class:`SystemClock`; replay uses
:class:`ReplayClock`, advanced only by the event loop; tests use
:class:`FrozenClock`. Given the same events and the same clock, the same code
produces the same decisions.

Convention: ``now()`` returns a **naive UTC** ``datetime``, matching the rest
of the codebase (``backend.domain.models.utcnow_naive``).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Protocol, runtime_checkable


@runtime_checkable
class Clock(Protocol):
    def now(self) -> datetime:
        """Current time as naive UTC."""
        ...


def to_naive_utc(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo is not None else value


def utc_timestamp(value: datetime) -> float:
    """Convert the project's naive UTC clock value to Unix seconds."""
    return value.replace(tzinfo=UTC).timestamp() if value.tzinfo is None else value.timestamp()


class SystemClock:
    """Wall clock. The only place in production code that reads it."""

    def now(self) -> datetime:
        return datetime.now(UTC).replace(tzinfo=None)

    def __repr__(self) -> str:
        return "SystemClock()"


class ClockWentBackwardsError(RuntimeError):
    """A replay tried to move time backwards: the event ordering is wrong."""


class ReplayClock:
    """Monotonic clock driven by the replay event loop."""

    def __init__(self, start: datetime | None = None) -> None:
        self._now = to_naive_utc(start) if start is not None else None

    def now(self) -> datetime:
        if self._now is None:
            raise RuntimeError("ReplayClock has not been advanced to any event yet.")
        return self._now

    def advance_to(self, when: datetime) -> None:
        target = to_naive_utc(when)
        if self._now is not None and target < self._now:
            raise ClockWentBackwardsError(
                f"replay clock cannot move backwards: {self._now.isoformat()} -> {target.isoformat()}"
            )
        self._now = target

    def __repr__(self) -> str:
        return f"ReplayClock({self._now.isoformat() if self._now else None})"


class FrozenClock:
    """Fixed, manually adjustable clock for tests."""

    def __init__(self, when: datetime) -> None:
        self._now = to_naive_utc(when)

    def now(self) -> datetime:
        return self._now

    def set(self, when: datetime) -> None:
        self._now = to_naive_utc(when)

    def tick(self, delta: timedelta) -> None:
        self._now = self._now + delta

    def __repr__(self) -> str:
        return f"FrozenClock({self._now.isoformat()})"


SYSTEM_CLOCK = SystemClock()


def resolve_clock(clock: Clock | None) -> Clock:
    """``clock`` if given, else the shared system clock."""
    return clock if clock is not None else SYSTEM_CLOCK

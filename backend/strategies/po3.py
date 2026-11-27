"""ICT Power of Three (PO3) state machine ``ict_po3@1.0.0``.

Bar-driven implementation of the spec ``strategy-playbook-contracts``:

    WAITING → ACCUMULATION → RANGE_LOCKED → SWEEP_DETECTED → RECLAIM_CONFIRMED
    → DISPLACEMENT_CONFIRMED → STRUCTURE_SHIFT_CONFIRMED → ENTRY_ELIGIBLE
    → EXECUTED | INVALIDATED | EXPIRED

* One instance per ``symbol + session_date + direction``.
* At most one transition per bar, except sweep + reclaim in the same candle.
* The bearish machine is the exact vertical mirror of the bullish one: every
  rule is written with ``s = +1`` (long) / ``-1`` (short) and the "sweep side"
  of the range (``range_low`` for long, ``range_high`` for short).
* The range is locked once and never recomputed.
* Numeric values are versioned research hypotheses (``initial_hypothesis``),
  not validated parameters. This module is NOT wired into the runtime yet.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

PO3_VERSION = "1.0.0"
Direction = Literal["long", "short"]
Variant = Literal["retest", "continuation"]

PO3_STATES = (
    "WAITING",
    "ACCUMULATION",
    "RANGE_LOCKED",
    "SWEEP_DETECTED",
    "RECLAIM_CONFIRMED",
    "DISPLACEMENT_CONFIRMED",
    "STRUCTURE_SHIFT_CONFIRMED",
    "ENTRY_ELIGIBLE",
    "EXECUTED",
    "INVALIDATED",
    "EXPIRED",
)
TERMINAL = {"EXECUTED", "INVALIDATED", "EXPIRED"}


@dataclass(frozen=True)
class Po3Params:
    version: str = PO3_VERSION
    accumulation_start_hour: int = 0  # Asia session, UTC
    accumulation_end_hour: int = 6
    max_range_atr: float = 3.0
    sweep_min_atr: float = 0.1
    sweep_min_ticks: int = 2
    sweep_max_atr: float = 1.5
    reclaim_bars: int = 3
    displacement_min_atr: float = 1.2
    displacement_body_ratio: float = 0.6
    displacement_bars: int = 4
    structure_bars: int = 4
    expiry_bars: int = 8
    stop_buffer_atr: float = 0.1
    target_r: float = 2.5
    min_rr_net: float = 2.0


@dataclass(frozen=True)
class Bar:
    index: int
    ts: datetime  # bar OPEN time, naive UTC
    open: float
    high: float
    low: float
    close: float


@dataclass
class Po3Result:
    state: str
    reason: str | None
    entry_price: float | None
    stop_loss: float | None
    take_profit: float | None
    transitions: list[tuple[int, str]]


class Po3SetupRegistry:
    """Blocks a repeated setup per symbol + session_date + direction + version."""

    def __init__(self) -> None:
        self._claimed: set[str] = set()

    def claim(self, key: str) -> bool:
        if key in self._claimed:
            return False
        self._claimed.add(key)
        return True


def _session_end(session_date: datetime) -> datetime:
    """New York close for the date, DST-aware (naive UTC)."""
    from backend.calendar import session_bounds_utc

    _, end = session_bounds_utc("ny", session_date)
    return end.replace(tzinfo=None)


class Po3StateMachine:
    def __init__(
        self,
        *,
        symbol: str,
        session_date: datetime,
        direction: Direction,
        atr: float,
        tick_size: float,
        variant: Variant = "retest",
        params: Po3Params | None = None,
        registry: Po3SetupRegistry | None = None,
    ) -> None:
        if atr <= 0 or tick_size <= 0:
            raise ValueError("atr and tick_size must be positive")
        self.symbol = symbol
        self.session_date = session_date
        self.direction: Direction = direction
        self.s = 1.0 if direction == "long" else -1.0
        self.atr = float(atr)
        self.tick = float(tick_size)
        self.variant: Variant = variant
        self.p = params or Po3Params()
        self.registry = registry
        self.session_end = _session_end(session_date)

        self.state = "WAITING"
        self.reason: str | None = None
        self.transitions: list[tuple[int, str]] = []
        self.range_high: float | None = None
        self.range_low: float | None = None
        self.sweep_bar: int | None = None
        self.reclaim_bar: int | None = None
        self.displacement_bar: int | None = None
        self.structure_bar: int | None = None
        self.structure_level: float | None = None  # swing confirmed before the sweep
        self.extreme: float | None = None  # sweep-side extreme from sweep to entry
        self.entry: float | None = None
        self.stop: float | None = None
        self.target: float | None = None
        self._moved_this_bar: list[str] = []

    # ------------------------------------------------------------------
    @property
    def setup_key(self) -> str:
        return f"{self.symbol}|{self.session_date.date().isoformat()}|{self.direction}|ict_po3@{self.p.version}"

    @property
    def sweep_side(self) -> float | None:
        return self.range_low if self.direction == "long" else self.range_high

    def _go(self, bar: Bar, state: str, reason: str | None = None) -> None:
        self.state = state
        self.reason = reason
        self.transitions.append((bar.index, state))
        self._moved_this_bar.append(state)

    def _can_move(self) -> bool:
        if not self._moved_this_bar:
            return True
        return self._moved_this_bar == ["SWEEP_DETECTED"] and self.state == "SWEEP_DETECTED"

    # ------------------------------------------------------------------
    def on_bar(
        self,
        bar: Bar,
        *,
        last_confirmed_swing: float | None = None,
        spread: float = 0.0,
        round_trip_cost: float = 0.0,
        fvg_edge: float | None = None,
        opposing_level: float | None = None,
    ) -> str:
        """Advance the machine with one CLOSED bar.

        ``last_confirmed_swing`` is the latest confirmed swing high (long) or
        swing low (short) available at this bar; it is captured at sweep time.
        """
        self._moved_this_bar = []
        if self.state in TERMINAL:
            return self.state
        p, s = self.p, self.s
        hour = bar.ts.hour
        in_asia = p.accumulation_start_hour <= hour < p.accumulation_end_hour

        if bar.ts >= self.session_end and self.state not in ("WAITING", "ACCUMULATION"):
            self._go(bar, "EXPIRED", "SESSION_END")
            return self.state

        if self.state == "WAITING":
            if in_asia:
                self._go(bar, "ACCUMULATION")
                self.range_high, self.range_low = bar.high, bar.low
            return self.state

        if self.state == "ACCUMULATION":
            if in_asia:
                self.range_high = max(self.range_high, bar.high)
                self.range_low = min(self.range_low, bar.low)
                return self.state
            if self.range_high - self.range_low > p.max_range_atr * self.atr:
                self._go(bar, "INVALIDATED", "RANGE_TOO_WIDE")
            else:
                self._go(bar, "RANGE_LOCKED")
            return self.state

        if self.state == "RANGE_LOCKED":
            extreme = bar.low if s > 0 else bar.high
            penetration = s * (self.sweep_side - extreme)
            min_pen = max(p.sweep_min_atr * self.atr, p.sweep_min_ticks * self.tick)
            if penetration > p.sweep_max_atr * self.atr:
                self._go(bar, "INVALIDATED", "BREAKOUT_NOT_SWEEP")
                return self.state
            if penetration >= min_pen:
                if self.registry is not None and not self.registry.claim(self.setup_key):
                    self._go(bar, "INVALIDATED", "DUPLICATE_SETUP")
                    return self.state
                self._go(bar, "SWEEP_DETECTED")
                self.sweep_bar = bar.index
                self.extreme = extreme
                self.structure_level = last_confirmed_swing
            # fall through: sweep + reclaim may happen in the same candle

        if self.state == "SWEEP_DETECTED" and self._can_move():
            self._track_extreme(bar)
            if s * (bar.close - self.sweep_side) > 0:
                self._go(bar, "RECLAIM_CONFIRMED")
                self.reclaim_bar = bar.index
            elif bar.index - self.sweep_bar >= p.reclaim_bars:
                self._go(bar, "INVALIDATED", "NO_RECLAIM")
            return self.state

        if self.state == "RECLAIM_CONFIRMED":
            self._track_extreme(bar)
            if bar.index - self.reclaim_bar > p.displacement_bars:
                self._go(bar, "INVALIDATED", "NO_DISPLACEMENT")
                return self.state
            body = s * (bar.close - bar.open)
            rng = bar.high - bar.low
            if rng > 0 and body >= p.displacement_min_atr * self.atr and body / rng >= p.displacement_body_ratio:
                self._go(bar, "DISPLACEMENT_CONFIRMED")
                self.displacement_bar = bar.index
            return self.state

        if self.state == "DISPLACEMENT_CONFIRMED":
            self._track_extreme(bar)
            if bar.index - self.displacement_bar > p.structure_bars or self.structure_level is None:
                self._go(bar, "INVALIDATED", "NO_STRUCTURE_SHIFT")
                return self.state
            if s * (bar.close - self.structure_level) > 0:
                self._go(bar, "STRUCTURE_SHIFT_CONFIRMED")
                self.structure_bar = bar.index
                self._compute_levels(bar, spread, round_trip_cost, fvg_edge, opposing_level)
            return self.state

        if self.state == "STRUCTURE_SHIFT_CONFIRMED":
            if s * (bar.close - self.stop) <= 0:
                self._go(bar, "INVALIDATED", "STRUCTURE_BROKEN")
            elif self.variant == "continuation":
                self._go(bar, "ENTRY_ELIGIBLE")
            elif s * (self.entry - (bar.low if s > 0 else bar.high)) >= 0:
                self._go(bar, "ENTRY_ELIGIBLE")  # price retested the entry zone
            elif bar.index - self.structure_bar > p.expiry_bars:  # 8 bars waited, 9th closes
                self._go(bar, "EXPIRED", "NO_ENTRY")
            return self.state

        return self.state

    def mark_executed(self, bar: Bar) -> None:
        if self.state != "ENTRY_ELIGIBLE":
            raise ValueError("only an ENTRY_ELIGIBLE setup can be executed")
        self._moved_this_bar = []
        self._go(bar, "EXECUTED")

    # ------------------------------------------------------------------
    def _track_extreme(self, bar: Bar) -> None:
        value = bar.low if self.s > 0 else bar.high
        self.extreme = min(self.extreme, value) if self.s > 0 else max(self.extreme, value)

    def _compute_levels(
        self,
        bar: Bar,
        spread: float,
        cost: float,
        fvg_edge: float | None,
        opposing: float | None,
    ) -> None:
        p, s = self.p, self.s
        if self.variant == "retest":
            zone = self.sweep_side
            if fvg_edge is not None:
                zone = max(zone, fvg_edge) if s > 0 else min(zone, fvg_edge)
            self.entry = zone
        else:
            self.entry = bar.close  # indicative; filled at the next executable quote
        buffer = max(p.stop_buffer_atr * self.atr, spread)
        self.stop = self.extreme - s * buffer
        risk = abs(self.entry - self.stop)
        target = self.entry + s * p.target_r * risk
        if opposing is not None and 0 < s * (opposing - self.entry) < p.target_r * risk:
            target = opposing
        self.target = target
        rr_net = (abs(self.target - self.entry) - cost) / (risk + cost)
        if rr_net < p.min_rr_net:
            self._go(bar, "INVALIDATED", "RR_TOO_LOW")

    def result(self) -> Po3Result:
        has_levels = self.state in ("STRUCTURE_SHIFT_CONFIRMED", "ENTRY_ELIGIBLE", "EXECUTED")
        return Po3Result(
            state=self.state,
            reason=self.reason,
            entry_price=self.entry if has_levels else None,
            stop_loss=self.stop if has_levels else None,
            take_profit=self.target if has_levels else None,
            transitions=list(self.transitions),
        )


__all__ = [
    "PO3_VERSION",
    "PO3_STATES",
    "Bar",
    "Po3Params",
    "Po3Result",
    "Po3SetupRegistry",
    "Po3StateMachine",
]

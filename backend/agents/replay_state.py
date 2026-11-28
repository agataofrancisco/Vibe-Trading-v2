"""Execution-cost model and portfolio bookkeeping shared by the replay kernel.

Extracted from the legacy ``pipeline_replay`` engine so the kernel
(``global_replay`` + ``replay_pipeline``) no longer depends on it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from backend.agents.risk_gate import EquitySnapshot


@dataclass(frozen=True)
class CostModel:
    """Round-trip execution cost assumptions.

    ``spread_bps`` is crossed once (entry), while commission and slippage are
    charged per side and therefore counted twice for a round trip. The cost is
    converted to R using the proposal's own stop distance, so a wider stop is
    less sensitive to a fixed bps cost. These are explicit assumptions, not
    broker-verified quotes; callers should override them with measured values
    when available.
    """

    spread_bps: float = 0.0
    commission_bps: float = 0.0
    slippage_bps: float = 0.0
    adverse_stop_gap: bool = True

    def __post_init__(self) -> None:
        for name in ("spread_bps", "commission_bps", "slippage_bps"):
            if float(getattr(self, name)) < 0.0:
                raise ValueError(f"{name} must be non-negative.")

    @property
    def total_bps(self) -> float:
        return float(self.spread_bps) + 2.0 * float(self.commission_bps) + 2.0 * float(self.slippage_bps)

    def cost_r(self, entry: float, risk_distance: float) -> float:
        if risk_distance <= 0.0:
            raise ValueError("risk_distance must be positive.")
        return (abs(float(entry)) * self.total_bps / 10_000.0) / float(risk_distance)

    def scaled(self, factor: float) -> "CostModel":
        """Same model with every cost multiplied by ``factor`` (cost stress)."""
        return CostModel(
            spread_bps=float(self.spread_bps) * factor,
            commission_bps=float(self.commission_bps) * factor,
            slippage_bps=float(self.slippage_bps) * factor,
            adverse_stop_gap=self.adverse_stop_gap,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "spread_bps": float(self.spread_bps),
            "commission_bps": float(self.commission_bps),
            "slippage_bps": float(self.slippage_bps),
            "total_bps": self.total_bps,
            "adverse_stop_gap": bool(self.adverse_stop_gap),
        }


@dataclass
class PortfolioState:
    equity: float
    day: date | None = None
    day_start_equity: float = 0.0
    trades_today: dict[str, int] = field(default_factory=dict)
    daily_risk_used: dict[str, float] = field(default_factory=dict)
    consecutive_losses: dict[str, int] = field(default_factory=dict)
    equity_history: list[EquitySnapshot] = field(default_factory=list)


def roll_day(state: PortfolioState, when: datetime | None) -> None:
    """Reset the per-day counters when the UTC day changes."""
    if when is None:
        return
    current = when.date()
    if state.day == current:
        return
    state.day = current
    state.day_start_equity = state.equity
    state.trades_today.clear()
    state.daily_risk_used.clear()


def daily_loss_pct(state: PortfolioState) -> float | None:
    if state.day_start_equity <= 0.0:
        return None
    return max(0.0, (state.day_start_equity - state.equity) / state.day_start_equity * 100.0)

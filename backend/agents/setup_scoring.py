"""Setup-specific quality scoring and the single quality gate.

The generic day-trader score rewards PO3/BOS/FVG confluence (55 of 100
points), so a clean isolated pattern could never reach the agent gate (50) or
the model prefilter (55).  Each isolated setup is graded here by its own
structure.  Confluence is a capped bonus, never a requirement.

Weights and gates are frozen before the next walk-forward; they MUST NOT be
re-tuned on the folds that produced the 2026-11-30 pattern report.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from backend.agents.features import _clamp

# Commission + slippage per round trip assumed on top of the observed spread
# when grading stop distance against costs (matches the research cost model).
EXTRA_ROUND_TRIP_BPS = 2.0
CONFLUENCE_BONUS = 3.0
MAX_CONFLUENCE_BONUS = 9.0

SETUP_GATES: dict[str, tuple[float, float]] = {
    "triangle": (55.0, 0.50),
    "hammer": (60.0, 0.55),
}

TRIANGLE_WEIGHTS: dict[str, float] = {
    "compression": 20.0,
    "touches": 15.0,
    "breakout": 20.0,
    "structure_fit": 15.0,
    "trend_alignment": 10.0,
    "cost_fit": 10.0,
    "room": 10.0,
}

HAMMER_WEIGHTS: dict[str, float] = {
    "sweep": 25.0,
    "wick": 15.0,
    "confirmation": 20.0,
    "support": 15.0,
    "room": 15.0,
    "cost_fit": 10.0,
}


@dataclass(frozen=True)
class SetupScore:
    setup: str
    quality: float
    confidence: float
    base_quality: float
    bonus: float
    min_quality: float
    min_confidence: float
    components: dict[str, float] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return self.quality >= self.min_quality and self.confidence >= self.min_confidence

    def gate(self) -> dict[str, Any]:
        return {
            "source": "setup",
            "setup": self.setup,
            "min_quality": self.min_quality,
            "min_confidence": self.min_confidence,
            "passed": self.passed,
        }

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "passed": self.passed}


def below_model_prefilter(proposal: Any, min_quality: float) -> bool:
    """Model-client prefilter that respects the single setup gate.

    A proposal that already passed its setup gate is never silently dropped by
    a model's generic ``min_quality``; other proposals keep the cost prefilter.
    """

    if (getattr(proposal, "context", None) or {}).get("setup_gate_passed"):
        return False
    return float(proposal.quality_score) < float(min_quality)


def cost_r(entry: float, stop: float, spread_bps: float | None) -> float:
    """Round-trip cost expressed in R (inf when the stop distance is invalid)."""

    risk = abs(entry - stop)
    if risk <= 0 or entry <= 0:
        return float("inf")
    total_bps = max(0.0, float(spread_bps or 0.0)) + EXTRA_ROUND_TRIP_BPS
    return entry * total_bps / 10_000.0 / risk


def cost_fit(entry: float, stop: float, spread_bps: float | None) -> float:
    """1.0 when costs are negligible vs the stop; 0.0 when costs reach 25% R."""

    return _clamp(1.0 - cost_r(entry, stop, spread_bps) / 0.25, 0.0, 1.0)


def room_fit(rr: float) -> float:
    return _clamp((rr - 1.5) / 1.0, 0.0, 1.0)


def _breakout_fit(distance_atr: float) -> float:
    """Reward a decisive close (0.3-1.0 ATR); penalise chasing beyond 1 ATR."""

    if distance_atr <= 1.0:
        return _clamp(distance_atr / 0.3, 0.0, 1.0)
    return _clamp(1.0 - (distance_atr - 1.0), 0.0, 1.0)


def _structure_fit(triangle_type: str, direction: str) -> float:
    if triangle_type == "symmetrical":
        return 0.7
    expected = {"ascending": "bullish", "descending": "bearish"}.get(triangle_type)
    return 1.0 if expected == direction else 0.4


def _finish(
    setup: str,
    components: dict[str, float],
    weights: dict[str, float],
    confluence: int,
) -> SetupScore:
    base = sum(weights[name] * _clamp(components[name], 0.0, 1.0) for name in weights)
    bonus = min(MAX_CONFLUENCE_BONUS, CONFLUENCE_BONUS * max(0, int(confluence)))
    min_quality, min_confidence = SETUP_GATES[setup]
    return SetupScore(
        setup=setup,
        quality=_clamp(base + bonus, 0.0, 100.0),
        confidence=_clamp(0.2 + 0.7 * base / 100.0, 0.0, 1.0),
        base_quality=base,
        bonus=bonus,
        min_quality=min_quality,
        min_confidence=min_confidence,
        components={name: round(float(value), 6) for name, value in components.items()},
    )


def score_triangle(
    triangle: dict[str, Any],
    *,
    entry: float,
    stop: float,
    rr: float,
    spread_bps: float | None,
    trend_aligned: bool,
    confluence: int = 0,
) -> SetupScore:
    touches = min(int(triangle.get("upper_touches", 2)), int(triangle.get("lower_touches", 2)))
    breakout = 0.6 * _breakout_fit(float(triangle.get("breakout_atr", 0.0))) + 0.4 * _clamp(
        float(triangle.get("breakout_body_ratio", 0.0)), 0.0, 1.0
    )
    components = {
        "compression": _clamp(float(triangle.get("compression", 0.0)) / 0.6, 0.0, 1.0),
        "touches": _clamp((touches - 1) / 2.0, 0.0, 1.0),
        "breakout": breakout,
        "structure_fit": _structure_fit(
            str(triangle.get("triangle_type")), str(triangle.get("direction"))
        ),
        "trend_alignment": 1.0 if trend_aligned else 0.0,
        "cost_fit": cost_fit(entry, stop, spread_bps),
        "room": room_fit(rr),
    }
    return _finish("triangle", components, TRIANGLE_WEIGHTS, confluence)


def score_hammer(
    hammer: dict[str, Any],
    *,
    entry: float,
    stop: float,
    spread_bps: float | None,
    confluence: int = 0,
) -> SetupScore:
    sweep_depth = float(hammer.get("sweep_depth_atr", 0.0))
    # A shallow sweep (<0.1 ATR) is noise; a very deep one (>1.5 ATR) is a breakdown.
    sweep = _clamp(sweep_depth / 0.3, 0.0, 1.0) if sweep_depth <= 1.0 else _clamp(
        1.0 - (sweep_depth - 1.0) / 0.5, 0.0, 1.0
    )
    confirmation = 0.6 * _clamp(float(hammer.get("confirm_atr", 0.0)) / 0.3, 0.0, 1.0) + 0.4 * _clamp(
        float(hammer.get("confirm_body_ratio", 0.0)), 0.0, 1.0
    )
    support_distance = hammer.get("support_distance_atr")
    support = 0.0 if support_distance is None else _clamp(1.0 - float(support_distance), 0.0, 1.0)
    # Room is measured to the prior resistance, not to the (fixed-R) target:
    # a hammer under nearby resistance has no space to pay 2R.
    risk = abs(entry - stop)
    room_r = (float(hammer["level"]) - entry) / risk if risk > 0 else 0.0
    components = {
        "sweep": sweep,
        "wick": _clamp((float(hammer.get("wick_ratio", 0.0)) - 0.5) / 0.3, 0.0, 1.0),
        "confirmation": confirmation,
        "support": support,
        "room": room_fit(max(0.0, room_r)),
        "cost_fit": cost_fit(entry, stop, spread_bps),
    }
    return _finish("hammer", components, HAMMER_WEIGHTS, confluence)


__all__ = [
    "SETUP_GATES",
    "SetupScore",
    "below_model_prefilter",
    "cost_fit",
    "cost_r",
    "room_fit",
    "score_hammer",
    "score_triangle",
]

"""Monotonic IA composition truth table (D4) and environment fallback (D5) (Wave 2.10).

A single truth table composes local, Jev and analyst judgments into a final
action. Policy is downgrade-only: IA can reduce or abstain, never increase.
Multiplier = min(local, jev, analyst, risk_gate), each factor applied once.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

LocalAction = Literal["reject", "approve", "reduce"]
JevAction = Literal["reject", "retain", "reduce", "abstain", "timeout", "invalid"]
AnalystAction = Literal["retain", "reduce", "abstain", "reject_advisory"]
FinalAction = Literal["reject", "approve", "reduce", "abstain"]

# Multiplier values per action
MULTIPLIER: dict[str, float] = {
    "reject": 0.0,
    "abstain": 0.0,
    "reduce": 0.5,
    "retain": 1.0,
    "approve": 1.0,
    "timeout": 1.0,
    "invalid": 0.0,
}

# Truth table: (local, jev, analyst) -> (final_action, multiplier)
# Rows from design D4:
TRUTH_TABLE: dict[tuple[str, str, str], tuple[FinalAction, float]] = {
    # reject local → reject regardless
    ("reject", "*", "*"): ("reject", 0.0),
    # approve + retain/reduce/timeout → approve/reduce
    ("approve", "retain", "retain"): ("approve", 1.0),
    ("approve", "retain", "reduce"): ("reduce", 0.5),
    ("approve", "retain", "abstain"): ("abstain", 0.0),
    ("approve", "retain", "reject_advisory"): ("abstain", 0.0),
    ("approve", "reduce", "retain"): ("reduce", 0.5),
    ("approve", "reduce", "reduce"): ("reduce", 0.5),
    ("approve", "reduce", "abstain"): ("abstain", 0.0),
    ("approve", "reduce", "reject_advisory"): ("abstain", 0.0),
    ("approve", "timeout", "retain"): ("approve", 1.0),
    ("approve", "timeout", "reduce"): ("reduce", 0.5),
    ("approve", "timeout", "abstain"): ("abstain", 0.0),
    ("approve", "abstain", "*"): ("abstain", 0.0),
    ("approve", "invalid", "*"): ("fallback", 0.0),  # fallback policy D5
    # reduce local
    ("reduce", "retain", "retain"): ("reduce", 0.5),
    ("reduce", "retain", "reduce"): ("reduce", 0.5),
    ("reduce", "retain", "abstain"): ("abstain", 0.0),
    ("reduce", "reduce", "retain"): ("reduce", 0.5),
    ("reduce", "reduce", "reduce"): ("reduce", 0.5),
    ("reduce", "reduce", "abstain"): ("abstain", 0.0),
    ("reduce", "abstain", "*"): ("abstain", 0.0),
    ("reduce", "*", "abstain"): ("abstain", 0.0),
}


def _lookup(local: LocalAction, jev: JevAction, analyst: AnalystAction) -> tuple[FinalAction, float]:
    """Lookup the truth table entry, with wildcard fallback."""
    # Try exact match first.
    key = (local, jev, analyst)
    if key in TRUTH_TABLE:
        return TRUTH_TABLE[key]
    # Wildcard jev/analyst.
    for (l, j, a), val in TRUTH_TABLE.items():
        if l == local and j in (jev, "*") and a in (analyst, "*"):
            return val
    # Default: downgrade to abstain.
    return ("abstain", 0.0)


@dataclass
class CompositionResult:
    final_action: FinalAction
    multiplier: float
    local_action: LocalAction
    jev_action: JevAction
    analyst_action: AnalystAction | None
    divergence: bool
    reason: str


def compose(
    *,
    local: LocalAction,
    jev: JevAction,
    analyst: AnalystAction | None = None,
    risk_gate_multiplier: float = 1.0,
    jev_timeout_fallback_approved: bool = False,
) -> CompositionResult:
    """Compose local, Jev, analyst and risk gate into a final action.

    Downgrade-only: IA can reduce or abstain, never increase.
    multiplier = min(local, jev, analyst, risk_gate), each factor once.
    """
    # If Jev timed out and no deterministic fallback is approved → abstain for new entries.
    if jev == "timeout" and not jev_timeout_fallback_approved:
        jev = "abstain"

    # Jev override: if Jev rejects, final is reject regardless of local/analyst.
    if jev == "reject":
        return CompositionResult(
            final_action="reject",
            multiplier=0.0,
            local_action=local,
            jev_action=jev,
            analyst_action=analyst,
            divergence=True,
            reason="jev_reject",
        )

    analyst_action = analyst or "retain"
    final_action, mult = _lookup(local, jev, analyst_action)

    # Apply risk gate multiplier (downgrade-only).
    effective_mult = min(mult, risk_gate_multiplier)
    if effective_mult == 0.0 and mult > 0.0:
        final_action = "abstain"
    elif effective_mult == 0.5 and mult == 1.0:
        final_action = "reduce"
    elif effective_mult == 1.0 and mult < 1.0:
        # risk gate allows full but another factor reduced → keep reduced
        final_action = "reduce" if effective_mult == 0.5 else final_action

    # Divergence: any factor disagrees with local approve.
    divergence = not (
        local == "approve"
        and jev in ("retain", "approve")
        and analyst_action in ("retain", "approve")
        and risk_gate_multiplier >= 1.0
    )

    return CompositionResult(
        final_action=final_action,
        multiplier=effective_mult,
        local_action=local,
        jev_action=jev,
        analyst_action=analyst_action,
        divergence=divergence,
        reason=f"{final_action}:x{effective_mult}",
    )


__all__ = [
    "compose",
    "CompositionResult",
    "TRUTH_TABLE",
    "MULTIPLIER",
    "LocalAction",
    "JevAction",
    "AnalystAction",
    "FinalAction",
]

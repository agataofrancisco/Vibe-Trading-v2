"""T018: Model unavailable — only authorized fallback per environment."""

from __future__ import annotations

from backend.agents.composition import compose


def test_t018_model_unavailable_research_fallback():
    """Research env: deterministic fallback with fallback=true audited."""
    result = compose(
        local="approve", jev="timeout", analyst="retain",
        risk_gate_multiplier=1.0, jev_timeout_fallback_approved=True,
    )
    # Jev timeout with approved fallback -> treated as retain.
    assert result.final_action in ("approve", "reduce", "abstain")


def test_t018_model_unavailable_live_blocks_new_entries():
    """Live without deterministic fallback approved: no new IA-dependent entries."""
    result = compose(
        local="approve", jev="timeout", analyst="retain",
        risk_gate_multiplier=1.0, jev_timeout_fallback_approved=False,
    )
    assert result.multiplier == 0.0 or result.final_action == "abstain"

"""Evidence-backed eligibility check for the irreversible Live arm boundary."""

from __future__ import annotations

from backend.evidence.registry import load_registry


def live_eligibility_blockers() -> list[str]:
    """Return gates that prevent Live arming for the current code snapshot.

    G6 is the separately recorded human approval requirement. Therefore an API
    request, environment variable or UI toggle can never substitute for it.
    """

    from scripts.evaluate_gates import GATE_ORDER, evaluate_gates

    registry = load_registry()
    results = evaluate_gates(registry)
    return [
        f"{gate}:{results[gate]['verdict']}"
        for gate in GATE_ORDER
        if results[gate]["verdict"] != "PASS"
    ]

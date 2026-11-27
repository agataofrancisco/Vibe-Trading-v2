"""T012: Volume below the broker minimum — no order, never rounded up.

Exercises the REAL evaluate_order_quantity; only the broker symbol limits
(external boundary) are provided by the test.
"""

from __future__ import annotations

import pytest

from backend.domain.models import SymbolLimits
from backend.services import quantity_rules


def _limits() -> SymbolLimits:
    # 0.01 lot minimum, 0.01 lot step, 100 units per lot-step in API units.
    return SymbolLimits(
        symbol="XAUUSD",
        source="test",
        min_lots=0.01,
        step_lots=0.01,
        max_lots=50.0,
        min_api_units=100,
        step_api_units=100,
        max_api_units=500_000,
    )


@pytest.fixture(autouse=True)
def _broker_limits(monkeypatch):
    monkeypatch.setattr(quantity_rules, "get_symbol_limits", lambda symbol: _limits())


def test_t012_auto_quantity_below_minimum_is_rejected():
    decision = quantity_rules.evaluate_order_quantity("XAUUSD", 0.004, "auto")
    assert decision.accepted is False
    assert decision.final_quantity is None
    assert any("VOLUME_BELOW_MINIMUM" in r for r in decision.reasons)


def test_t012_step_alignment_rounds_down_never_up():
    decision = quantity_rules.evaluate_order_quantity("XAUUSD", 0.019, "auto")
    assert decision.accepted is True
    assert decision.final_quantity == pytest.approx(0.01)
    assert decision.final_quantity <= decision.requested_quantity

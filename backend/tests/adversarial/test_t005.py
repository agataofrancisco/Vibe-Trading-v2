"""T005: Restart after ambiguous submission — reconcile before any resend.

Exercises the REAL OrderIntent lifecycle: a dispatched order without ACK is
UNKNOWN; it can only go through RECOVERY_REQUIRED (reconciliation) and can
never be re-dispatched directly.
"""

from __future__ import annotations

import pytest

from backend.services.order_lifecycle import OrderIntent, OrderLedger, OrderState


def _dispatched_intent() -> OrderIntent:
    intent = OrderIntent(
        intent_id="INT-RESTART-1",
        correlation_id="P-RESTART-1",
        account_id="DEMO-1",
        environment="DEMO",
        symbol="XAUUSD",
        side="buy",
        quantity=0.01,
    )
    intent.transition(OrderState.VALIDATED)
    intent.transition(OrderState.RESERVED)
    intent.transition(OrderState.DISPATCHED)
    return intent


def test_t005_ambiguous_submission_cannot_be_redispatched_without_recovery():
    intent = _dispatched_intent()
    intent.mark_unknown("crash before broker ACK")

    assert intent.state is OrderState.UNKNOWN
    with pytest.raises(Exception):
        intent.transition(OrderState.DISPATCHED)  # no blind resend
    with pytest.raises(Exception):
        intent.transition(OrderState.RESERVED)  # must reconcile first


def test_t005_recovery_is_required_before_a_new_dispatch_path():
    ledger = OrderLedger()
    intent = _dispatched_intent()
    ledger.create(intent)
    intent.mark_unknown("crash before broker ACK")
    intent.require_recovery()
    ledger.update(intent)

    assert ledger.get("INT-RESTART-1").state is OrderState.RECOVERY_REQUIRED
    # Same intent id cannot be created again on restart (no duplicate order).
    with pytest.raises(ValueError):
        ledger.create(_dispatched_intent())
    assert len(ledger.list_by_state(OrderState.RECOVERY_REQUIRED)) == 1

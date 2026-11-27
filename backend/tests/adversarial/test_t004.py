"""T004: Same event replayed many times — exactly one execution.

Exercises the REAL replay driver idempotency and the REAL OrderLedger.
"""

from __future__ import annotations

import pytest

from backend.services.order_lifecycle import OrderIntent, OrderLedger
from backend.tests.adversarial._replay_helpers import ScriptedAgent, make_frame, run_driver


def test_t004_same_proposal_emitted_every_bar_executes_once(engine_config):
    """The agent re-emits the same proposal_id on every bar: one trade only."""
    bars = [(2000.0, 2001.0, 1999.0, 2000.0)] * 2 + [(2000.0, 2001.0, 1999.5, 2000.5)] * 10
    frame = make_frame(bars)
    spec = {"direction": "long", "entry": 2000.0, "stop": 1990.0, "target": 2030.0}
    agent = ScriptedAgent({i: spec for i in range(1, len(bars))}, frame, fixed_id="P-DUP-1")

    result = run_driver(frame, agent, engine_config)

    assert len(result.trades) == 1
    assert len(result.duplicates_rejected) >= 5
    assert all(d["reason"] == "duplicate_rejected" for d in result.duplicates_rejected)


def test_t004_order_ledger_rejects_duplicate_intent_100_times():
    ledger = OrderLedger()
    created = 0
    for _ in range(100):
        intent = OrderIntent(
            intent_id="INT-P-DUP-1",
            correlation_id="P-DUP-1",
            account_id="DEMO-1",
            environment="DEMO",
            symbol="XAUUSD",
            side="buy",
            quantity=0.01,
        )
        try:
            ledger.create(intent)
            created += 1
        except ValueError:
            continue
    assert created == 1
    assert len(ledger.snapshot()) == 1
    with pytest.raises(ValueError):
        ledger.create(ledger.get("INT-P-DUP-1"))

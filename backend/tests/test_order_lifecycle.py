"""Tests for the order lifecycle state machine (harden-ctrader-execution)."""

import pytest

from backend.services.order_lifecycle import (
    OrderIntent,
    OrderLedger,
    OrderState,
    default_ledger,
    is_valid_transition,
)


def test_valid_transitions():
    assert is_valid_transition(OrderState.CREATED, OrderState.VALIDATED)
    assert is_valid_transition(OrderState.VALIDATED, OrderState.RESERVED)
    assert is_valid_transition(OrderState.RESERVED, OrderState.DISPATCHED)
    assert is_valid_transition(OrderState.DISPATCHED, OrderState.ACKNOWLEDGED)
    assert is_valid_transition(OrderState.ACKNOWLEDGED, OrderState.FILLED)
    assert is_valid_transition(OrderState.FILLED, OrderState.PROTECTION_VERIFIED)
    assert is_valid_transition(OrderState.PROTECTION_VERIFIED, OrderState.MANAGED)
    assert is_valid_transition(OrderState.MANAGED, OrderState.CLOSED)
    assert is_valid_transition(OrderState.CLOSED, OrderState.SETTLED)


def test_invalid_transitions():
    assert not is_valid_transition(OrderState.CREATED, OrderState.FILLED)
    assert not is_valid_transition(OrderState.FILLED, OrderState.CREATED)
    assert not is_valid_transition(OrderState.SETTLED, OrderState.CLOSED)
    assert not is_valid_transition(OrderState.REJECTED, OrderState.VALIDATED)


def test_intent_transition_valid():
    intent = OrderIntent(
        intent_id="i-1",
        correlation_id="c-1",
        account_id="ACCT-1",
        environment="demo",
        symbol="XAUUSD",
        side="buy",
        quantity=0.1,
    )
    assert intent.state == OrderState.CREATED
    intent.transition(OrderState.VALIDATED)
    assert intent.state == OrderState.VALIDATED
    intent.transition(OrderState.RESERVED)
    assert intent.state == OrderState.RESERVED


def test_intent_transition_invalid():
    intent = OrderIntent(
        intent_id="i-2",
        correlation_id="c-2",
        account_id="ACCT-1",
        environment="demo",
        symbol="XAUUSD",
        side="sell",
        quantity=0.1,
    )
    with pytest.raises(ValueError):
        intent.transition(OrderState.FILLED)  # cannot jump from CREATED to FILLED


def test_ack_is_not_fill():
    intent = OrderIntent(
        intent_id="i-3",
        correlation_id="c-3",
        account_id="ACCT-1",
        environment="demo",
        symbol="EURUSD",
        side="buy",
        quantity=0.1,
    )
    intent.transition(OrderState.VALIDATED)
    intent.transition(OrderState.RESERVED)
    intent.transition(OrderState.DISPATCHED)
    intent.acknowledge(broker_ack_id="ack-123")
    assert intent.state == OrderState.ACKNOWLEDGED
    # ACK is not FILL
    assert intent.fill_price is None
    assert intent.fill_quantity is None


def test_fill_requires_ack_or_partial():
    intent = OrderIntent(
        intent_id="i-4",
        correlation_id="c-4",
        account_id="ACCT-1",
        environment="demo",
        symbol="GBPUSD",
        side="sell",
        quantity=0.1,
    )
    # Cannot fill directly from DISPATCHED
    intent.transition(OrderState.VALIDATED)
    intent.transition(OrderState.RESERVED)
    intent.transition(OrderState.DISPATCHED)
    with pytest.raises(ValueError):
        intent.fill(fill_price=100.0, fill_quantity=0.1)

    # Must acknowledge first
    intent.acknowledge()
    intent.fill(fill_price=100.0, fill_quantity=0.1)
    assert intent.state == OrderState.FILLED
    assert intent.fill_price == 100.0
    assert intent.fill_quantity == 0.1


def test_protection_verification_after_fill():
    intent = OrderIntent(
        intent_id="i-5",
        correlation_id="c-5",
        account_id="ACCT-1",
        environment="demo",
        symbol="XAUUSD",
        side="buy",
        quantity=0.1,
    )
    intent.transition(OrderState.VALIDATED)
    intent.transition(OrderState.RESERVED)
    intent.transition(OrderState.DISPATCHED)
    intent.acknowledge()
    intent.fill(fill_price=2000.0, fill_quantity=0.1)

    # Protection not yet verified -> cannot go to MANAGED
    with pytest.raises(ValueError):
        intent.transition(OrderState.MANAGED)

    intent.verify_protection(stop_loss=1990.0, take_profit=2020.0, verified=True)
    assert intent.state == OrderState.PROTECTION_VERIFIED
    assert intent.protection_sl == 1990.0
    assert intent.protection_tp == 2020.0
    assert intent.protection_verified is True

    # Now can transition to MANAGED
    intent.transition(OrderState.MANAGED)
    assert intent.state == OrderState.MANAGED


def test_protection_failed_blocks_managed():
    intent = OrderIntent(
        intent_id="i-6",
        correlation_id="c-6",
        account_id="ACCT-1",
        environment="demo",
        symbol="XAUUSD",
        side="buy",
        quantity=0.1,
    )
    intent.transition(OrderState.VALIDATED)
    intent.transition(OrderState.RESERVED)
    intent.transition(OrderState.DISPATCHED)
    intent.acknowledge()
    intent.fill(fill_price=2000.0, fill_quantity=0.1)
    intent.verify_protection(stop_loss=None, take_profit=None, verified=False)
    assert intent.state == OrderState.PROTECTION_FAILED

    # Cannot go to MANAGED with failed protection
    with pytest.raises(ValueError):
        intent.transition(OrderState.MANAGED)


def test_close_flow():
    intent = OrderIntent(
        intent_id="i-7",
        correlation_id="c-7",
        account_id="ACCT-1",
        environment="demo",
        symbol="XAUUSD",
        side="buy",
        quantity=0.1,
    )
    intent.transition(OrderState.VALIDATED)
    intent.transition(OrderState.RESERVED)
    intent.transition(OrderState.DISPATCHED)
    intent.acknowledge()
    intent.fill(fill_price=2000.0, fill_quantity=0.1)
    intent.verify_protection(stop_loss=1990.0, take_profit=2020.0, verified=True)
    intent.transition(OrderState.MANAGED)
    intent.close()
    assert intent.state == OrderState.CLOSED
    intent.close()
    assert intent.state == OrderState.SETTLED


def test_mark_unknown_and_recovery():
    intent = OrderIntent(
        intent_id="i-8",
        correlation_id="c-8",
        account_id="ACCT-1",
        environment="demo",
        symbol="XAUUSD",
        side="buy",
        quantity=0.1,
    )
    intent.transition(OrderState.VALIDATED)
    intent.transition(OrderState.RESERVED)
    intent.transition(OrderState.DISPATCHED)
    intent.mark_unknown("broker timeout")
    assert intent.state == OrderState.UNKNOWN

    intent.require_recovery()
    assert intent.state == OrderState.RECOVERY_REQUIRED

    # Can recover back to RESERVED
    intent.transition(OrderState.RESERVED)
    assert intent.state == OrderState.RESERVED


def test_ledger_create_and_get():
    ledger = OrderLedger()
    intent = OrderIntent(
        intent_id="l-1",
        correlation_id="c-1",
        account_id="ACCT-1",
        environment="demo",
        symbol="XAUUSD",
        side="buy",
        quantity=0.1,
    )
    ledger.create(intent)
    fetched = ledger.get("l-1")
    assert fetched is not None
    assert fetched.intent_id == "l-1"
    assert fetched.state == OrderState.CREATED


def test_ledger_duplicate_create_rejected():
    ledger = OrderLedger()
    intent = OrderIntent(
        intent_id="l-2",
        correlation_id="c-2",
        account_id="ACCT-1",
        environment="demo",
        symbol="XAUUSD",
        side="buy",
        quantity=0.1,
    )
    ledger.create(intent)
    with pytest.raises(ValueError):
        ledger.create(intent)


def test_ledger_update_nonexistent():
    ledger = OrderLedger()
    intent = OrderIntent(
        intent_id="l-3",
        correlation_id="c-3",
        account_id="ACCT-1",
        environment="demo",
        symbol="XAUUSD",
        side="buy",
        quantity=0.1,
    )
    with pytest.raises(ValueError):
        ledger.update(intent)


def test_default_ledger_is_singleton():
    assert default_ledger is not None
    assert isinstance(default_ledger, OrderLedger)

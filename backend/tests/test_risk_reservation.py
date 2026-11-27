"""Tests for the atomic risk reservation store (harden-risk-and-portfolio)."""

import threading
import time

import pytest

from backend.services.risk_reservation import (
    ReservationError,
    RiskReservation,
    RiskReservationStore,
    default_store,
)


def test_reserve_and_get():
    store = RiskReservationStore()
    res = store.reserve(
        account_id="ACCT-1",
        symbol="XAUUSD",
        environment="demo",
        risk_amount=50.0,
        ttl_seconds=60.0,
        reason="test reserve",
    )
    assert res.state == "RESERVED"
    assert res.risk_amount == 50.0
    assert res.account_id == "ACCT-1"
    assert res.symbol == "XAUUSD"

    fetched = store.get(reservation_id=res.reservation_id)
    assert fetched is not None
    assert fetched.reservation_id == res.reservation_id
    assert fetched.state == "RESERVED"


def test_reserve_invalid_amount():
    store = RiskReservationStore()
    with pytest.raises(ReservationError):
        store.reserve(
            account_id="ACCT-1",
            symbol="XAUUSD",
            environment="demo",
            risk_amount=0.0,
        )
    with pytest.raises(ReservationError):
        store.reserve(
            account_id="ACCT-1",
            symbol="XAUUSD",
            environment="demo",
            risk_amount=-10.0,
        )


def test_settle_is_idempotent():
    store = RiskReservationStore()
    res = store.reserve(
        account_id="ACCT-1",
        symbol="EURUSD",
        environment="demo",
        risk_amount=25.0,
        ttl_seconds=60.0,
    )
    settled1 = store.settle(reservation_id=res.reservation_id)
    assert settled1.state == "SETTLED"
    assert settled1.settled_at is not None

    settled2 = store.settle(reservation_id=res.reservation_id)
    assert settled2.state == "SETTLED"


def test_settle_expired_reservation_fails():
    store = RiskReservationStore()
    res = store.reserve(
        account_id="ACCT-1",
        symbol="GBPUSD",
        environment="demo",
        risk_amount=10.0,
        ttl_seconds=0.1,
    )
    time.sleep(0.2)
    with pytest.raises(ReservationError):
        store.settle(reservation_id=res.reservation_id)


def test_release_is_idempotent():
    store = RiskReservationStore()
    res = store.reserve(
        account_id="ACCT-1",
        symbol="XAUUSD",
        environment="demo",
        risk_amount=15.0,
        ttl_seconds=60.0,
    )
    released1 = store.release(reservation_id=res.reservation_id)
    assert released1.state == "RELEASED"

    released2 = store.release(reservation_id=res.reservation_id)
    assert released2.state == "RELEASED"


def test_release_settled_is_noop():
    store = RiskReservationStore()
    res = store.reserve(
        account_id="ACCT-1",
        symbol="XAUUSD",
        environment="demo",
        risk_amount=10.0,
        ttl_seconds=60.0,
    )
    store.settle(reservation_id=res.reservation_id)
    released = store.release(reservation_id=res.reservation_id)
    assert released.state == "SETTLED"


def test_expire_stale_marks_expired():
    store = RiskReservationStore()
    res = store.reserve(
        account_id="ACCT-1",
        symbol="XAUUSD",
        environment="demo",
        risk_amount=5.0,
        ttl_seconds=0.1,
    )
    time.sleep(0.2)
    expired = store.expire_stale()
    assert res.reservation_id in expired

    fetched = store.get(reservation_id=res.reservation_id)
    assert fetched is not None
    assert fetched.state == "EXPIRED"


def test_reserved_risk_excludes_expired_and_released():
    store = RiskReservationStore()
    r1 = store.reserve(
        account_id="ACCT-1",
        symbol="XAUUSD",
        environment="demo",
        risk_amount=100.0,
        ttl_seconds=60.0,
    )
    r2 = store.reserve(
        account_id="ACCT-1",
        symbol="XAUUSD",
        environment="demo",
        risk_amount=50.0,
        ttl_seconds=60.0,
    )
    assert store.reserved_risk(account_id="ACCT-1", symbol="XAUUSD", environment="demo") == 150.0

    store.release(reservation_id=r1.reservation_id)
    assert store.reserved_risk(account_id="ACCT-1", symbol="XAUUSD", environment="demo") == 50.0

    store.settle(reservation_id=r2.reservation_id)
    assert store.reserved_risk(account_id="ACCT-1", symbol="XAUUSD", environment="demo") == 0.0


def test_different_accounts_symbols_environments_are_isolated():
    store = RiskReservationStore()
    store.reserve(
        account_id="ACCT-1",
        symbol="XAUUSD",
        environment="demo",
        risk_amount=100.0,
        ttl_seconds=60.0,
    )
    assert store.reserved_risk(account_id="ACCT-2", symbol="XAUUSD", environment="demo") == 0.0
    assert store.reserved_risk(account_id="ACCT-1", symbol="EURUSD", environment="demo") == 0.0
    assert store.reserved_risk(account_id="ACCT-1", symbol="XAUUSD", environment="live") == 0.0


def test_concurrent_reservations_do_not_overbook():
    """Two threads reserving for the same account/symbol must be serialized."""
    store = RiskReservationStore()
    results: list[object] = []
    errors: list[BaseException] = []

    def worker():
        try:
            res = store.reserve(
                account_id="ACCT-CONC",
                symbol="XAUUSD",
                environment="demo",
                risk_amount=10.0,
                ttl_seconds=5.0,
            )
            results.append(res)
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(errors) == 0, f"Unexpected errors: {errors}"
    assert len(results) == 10
    # All 10 reservations of 10.0 should coexist; store doesn't enforce budget,
    # but atomicity means no lost reservations.
    total = store.reserved_risk(
        account_id="ACCT-CONC", symbol="XAUUSD", environment="demo"
    )
    assert total == 100.0


def test_default_store_is_singleton():
    assert default_store is not None
    assert isinstance(default_store, RiskReservationStore)


def test_reservation_dataclass_is_frozen():
    res = RiskReservation(
        reservation_id="r-1",
        account_id="ACCT-1",
        symbol="XAUUSD",
        environment="demo",
        risk_amount=10.0,
        state="RESERVED",
        created_at=__import__("datetime").datetime(2026, 11, 26, 10, 0),
        expires_at=__import__("datetime").datetime(2026, 11, 26, 10, 10),
    )
    with pytest.raises(Exception):
        res.risk_amount = 999.0

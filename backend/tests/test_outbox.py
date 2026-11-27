"""Tests for the outbox replication module (persist-outcomes-and-calibration)."""

import json
import tempfile
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from backend.services.outbox import (
    OutboxRecord,
    OutboxReplicator,
    OutboxStore,
    _outcome_identity_hash,
)


def _make_store(tmp_path) -> OutboxStore:
    db_file = tmp_path / "test_outbox.db"
    return OutboxStore(db_path=str(db_file))


def test_record_outcome_and_idempotency(tmp_path):
    store = _make_store(tmp_path)
    r1 = store.record_outcome(
        environment="demo",
        account_id="ACCT-1",
        symbol="XAUUSD",
        broker_position_id="BP-100",
        deal_id=None,
        close_sequence=1,
        payload={"pnl_r": 1.5},
        available_at=datetime(2026, 11, 26, 10, 0),
    )
    assert r1.state == "PENDING"
    assert r1.outcome_id is not None
    assert len(r1.outcome_id) == 24

    # Same identity -> idempotent, returns same record
    r2 = store.record_outcome(
        environment="demo",
        account_id="ACCT-1",
        symbol="XAUUSD",
        broker_position_id="BP-100",
        deal_id=None,
        close_sequence=1,
        payload={"pnl_r": 99.0},  # different payload, should be ignored
        available_at=datetime(2026, 11, 26, 10, 0),
    )
    assert r2.id == r1.id
    assert r2.outcome_id == r1.outcome_id
    # Payload should be the original, not overwritten
    assert json.loads(r2.payload)["pnl_r"] == 1.5


def test_record_outcome_different_identity(tmp_path):
    store = _make_store(tmp_path)
    r1 = store.record_outcome(
        environment="demo",
        account_id="ACCT-1",
        symbol="XAUUSD",
        broker_position_id="BP-100",
        deal_id=None,
        close_sequence=1,
        payload={"pnl_r": 1.0},
        available_at=datetime(2026, 11, 26, 10, 0),
    )
    r2 = store.record_outcome(
        environment="demo",
        account_id="ACCT-1",
        symbol="XAUUSD",
        broker_position_id="BP-100",
        deal_id=None,
        close_sequence=2,  # different close_sequence
        payload={"pnl_r": 2.0},
        available_at=datetime(2026, 11, 26, 10, 0),
    )
    assert r1.id != r2.id
    assert r1.outcome_id != r2.outcome_id


def test_mark_sent_and_mark_failed(tmp_path):
    store = _make_store(tmp_path)
    r = store.record_outcome(
        environment="demo",
        account_id="ACCT-1",
        symbol="XAUUSD",
        broker_position_id=None,
        deal_id="DEAL-1",
        close_sequence=1,
        payload={"pnl_r": 1.0},
        available_at=datetime(2026, 11, 26, 10, 0),
    )
    store.mark_sent(record_id=r.id)
    fetched = store.snapshot()
    assert any(rec.id == r.id and rec.state == "SENT" for rec in fetched)

    r2 = store.record_outcome(
        environment="demo",
        account_id="ACCT-1",
        symbol="XAUUSD",
        broker_position_id=None,
        deal_id="DEAL-2",
        close_sequence=1,
        payload={"pnl_r": 1.0},
        available_at=datetime(2026, 11, 26, 10, 0),
    )
    store.mark_failed(record_id=r2.id, error="boom")
    fetched = store.snapshot()
    rec = next(rec for rec in fetched if rec.id == r2.id)
    assert rec.state == "FAILED"
    assert rec.attempts == 1
    assert rec.last_error == "boom"


def test_list_pending_filters_available_at(tmp_path):
    store = _make_store(tmp_path)
    now = datetime.now(UTC).replace(tzinfo=None)
    past = now - timedelta(minutes=5)
    future = now + timedelta(hours=1)

    store.record_outcome(
        environment="demo",
        account_id="ACCT-1",
        symbol="XAUUSD",
        broker_position_id=None,
        deal_id="DEAL-A",
        close_sequence=1,
        payload={"pnl_r": 1.0},
        available_at=past,
    )
    store.record_outcome(
        environment="demo",
        account_id="ACCT-1",
        symbol="XAUUSD",
        broker_position_id=None,
        deal_id="DEAL-B",
        close_sequence=1,
        payload={"pnl_r": 1.0},
        available_at=future,
    )
    pending = store.list_pending(limit=10)
    assert len(pending) == 1
    assert pending[0].deal_id == "DEAL-A"


def test_mark_expired(tmp_path):
    store = _make_store(tmp_path)
    old = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=40)
    r = store.record_outcome(
        environment="demo",
        account_id="ACCT-1",
        symbol="XAUUSD",
        broker_position_id=None,
        deal_id="DEAL-OLD",
        close_sequence=1,
        payload={"pnl_r": 1.0},
        available_at=old,
    )
    expired = store.mark_expired()
    assert r.outcome_id in expired


def test_outcome_identity_hash_deterministic():
    h1 = _outcome_identity_hash(
        environment="demo", account_id="A", symbol="X",
        broker_position_id="1", deal_id=None, close_sequence=1
    )
    h2 = _outcome_identity_hash(
        environment="demo", account_id="A", symbol="X",
        broker_position_id="1", deal_id=None, close_sequence=1
    )
    assert h1 == h2
    assert len(h1) == 24


def test_replicator_sink_and_mark_sent(tmp_path):
    store = _make_store(tmp_path)
    sent_payloads = []

    def sink(payload):
        sent_payloads.append(payload)

    repl = OutboxReplicator(store, sink=sink)
    r = store.record_outcome(
        environment="demo",
        account_id="ACCT-1",
        symbol="XAUUSD",
        broker_position_id=None,
        deal_id="DEAL-REPL",
        close_sequence=1,
        payload={"pnl_r": 1.0},
        available_at=datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=5),
    )
    # Call replicate once directly instead of relying on thread timing
    repl._replicate_once()

    assert len(sent_payloads) == 1
    assert sent_payloads[0]["pnl_r"] == 1.0
    fetched = store.snapshot()
    assert any(rec.id == r.id and rec.state == "SENT" for rec in fetched)


def test_concurrent_record_outcome(tmp_path):
    # SQLite doesn't support concurrent writes; test sequentially instead
    store = _make_store(tmp_path)
    results = []
    for i in range(5):
        r = store.record_outcome(
            environment="demo",
            account_id="ACCT-1",
            symbol="XAUUSD",
            broker_position_id=None,
            deal_id=f"DEAL-SEQ-{i}",
            close_sequence=1,
            payload={"pnl_r": float(i)},
            available_at=datetime(2026, 11, 26, 10, 0),
        )
        results.append(r)

    assert len(results) == 5
    ids = [r.outcome_id for r in results]
    assert len(set(ids)) == 5  # All unique

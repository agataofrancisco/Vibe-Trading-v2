"""T006: PostgreSQL failure — outcome stays in the local outbox and is replicated once.

Exercises the REAL OutboxStore (SQLite). Postgres is the external boundary and
is represented by the replication sink.
"""

from __future__ import annotations

from datetime import timedelta

from backend.domain.models import utcnow_naive
from backend.services.outbox import OutboxStore


def _record(store: OutboxStore):
    return store.record_outcome(
        environment="demo",
        account_id="demo-1",
        symbol="XAUUSD",
        broker_position_id="POS-1",
        deal_id="DEAL-1",
        close_sequence=1,
        payload={"pnl_r": -1.0},
        available_at=utcnow_naive() - timedelta(seconds=1),
    )


def test_t006_postgres_down_outcome_kept_and_replicated_exactly_once(tmp_path):
    # The autouse fixture in backend/tests/conftest.py isolates the SQLite DB.
    store = OutboxStore(db_path=str(tmp_path / "ledger.db"))

    first = _record(store)
    second = _record(store)  # same outcome re-recorded during the outage
    assert first.outcome_id == second.outcome_id

    pending = store.list_pending()
    assert [r.outcome_id for r in pending] == [first.outcome_id]

    replicated: list[str] = []

    def postgres_sink(record) -> None:  # external boundary
        replicated.append(record.outcome_id)

    for record in store.list_pending():
        postgres_sink(record)
        store.mark_sent(record_id=record.id)

    assert replicated == [first.outcome_id]
    assert store.list_pending() == []

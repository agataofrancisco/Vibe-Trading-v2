from concurrent.futures import ThreadPoolExecutor
import sqlite3

import pytest

from backend.services.ctrader_writer import WriterBusy, writer_lease
from backend.storage.ctrader_lifecycle import append_transition, current_state, init_lifecycle, record_execution_event


def test_durable_lifecycle_rejects_invalid_and_deduplicates_after_restart(tmp_path):
    path = tmp_path / "lifecycle.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE order_intents(id INTEGER PRIMARY KEY, details_json TEXT)")
        db.execute("INSERT INTO order_intents VALUES (1, ?)", (
            '{"client_msg_id":"cid","dispatch_scope":{"account_id":1,"account_type":"demo"}}',
        ))
        init_lifecycle(db)
        for state in ("CREATED", "VALIDATED", "RESERVED", "DISPATCHED"):
            assert append_transition(db, 1, state, event_key=state, evidence={})
        assert not append_transition(db, 1, "CLOSED", event_key="bad", evidence={})
        assert record_execution_event(
            db, account_id=1, environment="demo", client_order_id="cid",
            execution_type="ORDER_PARTIAL_FILL", payload={"deal": {"dealId": "7"}},
        )
    with sqlite3.connect(path) as db:
        assert current_state(db, 1) == "PARTIALLY_FILLED"
        assert not record_execution_event(
            db, account_id=1, environment="demo", client_order_id="cid",
            execution_type="ORDER_PARTIAL_FILL", payload={"deal": {"dealId": "7"}},
        )
        assert not record_execution_event(
            db, account_id=1, environment="live", client_order_id="cid",
            execution_type="ORDER_FILLED", payload={"deal": {"dealId": "8"}},
        )
        assert record_execution_event(
            db, account_id=1, environment="demo", client_order_id="cid",
            execution_type="ORDER_FILLED", payload={"deal": {"dealId": "8"}},
        )
        assert not record_execution_event(
            db, account_id=1, environment="demo", client_order_id="cid",
            execution_type="ORDER_ACCEPTED", payload={"order": {"orderId": "9"}},
        )
        assert current_state(db, 1) == "FILLED"
        assert db.execute("SELECT count(*) FROM ctrader_lifecycle_events WHERE event_key='bad' AND applied=0").fetchone()[0] == 1


def test_writer_lease_blocks_second_worker_and_increments_fence(tmp_path):
    path = tmp_path / "ledger.db"

    def competing_worker():
        with writer_lease(path):
            pytest.fail("competing worker was admitted")

    with writer_lease(path) as first:
        with writer_lease(path) as nested:
            assert nested == first
        with ThreadPoolExecutor(max_workers=1) as pool:
            with pytest.raises(WriterBusy):
                pool.submit(competing_worker).result()
    with writer_lease(path) as second:
        assert second > first



def test_writer_gate_blocks_other_process_and_recovers_after_crash(tmp_path):
    import subprocess
    import sys

    path = tmp_path / "ledger.db"
    code = """
import os, sys
from pathlib import Path
from backend.services.ctrader_writer import WriterBusy, writer_lease
try:
    with writer_lease(Path(sys.argv[1])) as token:
        print(token, flush=True)
        os._exit(19)
except WriterBusy:
    sys.exit(41)
"""
    with writer_lease(path) as first:
        blocked = subprocess.run([sys.executable, "-c", code, str(path)], capture_output=True, text=True)
        assert blocked.returncode == 41, blocked.stderr
    crashed = subprocess.run([sys.executable, "-c", code, str(path)], capture_output=True, text=True)
    assert crashed.returncode == 19, crashed.stderr
    crashed_token = int(crashed.stdout.strip())
    assert crashed_token > first
    with writer_lease(path) as recovered:
        assert recovered > crashed_token

"""Same-host single writer using a crash-released SQLite lock and durable fence.

The gate is held across the entire broker mutation. No TTL-based takeover is
allowed during a paused or slow call because cTrader cannot enforce our token.
All replicas MUST use the same DB path on a local filesystem with SQLite locks.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from uuid import uuid4

from backend.storage import db as db_module

_local = threading.local()


class WriterBusy(RuntimeError):
    pass


@contextmanager
def writer_lease(db_path: Path | None = None):
    path = Path(db_path or db_module.SETTINGS.db_path).resolve()
    key = str(path)
    held = getattr(_local, "held", None)
    if held is not None:
        if held[0] != key:
            raise WriterBusy("Cannot nest cTrader writers for different ledgers")
        yield held[1]
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    gate = sqlite3.connect(str(path) + ".ctrader-gate", timeout=0.0)
    metadata = None
    try:
        try:
            gate.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            raise WriterBusy("Another cTrader worker holds the writer lease") from exc
        metadata = sqlite3.connect(str(path) + ".ctrader-fence", timeout=1.0)
        metadata.execute("CREATE TABLE IF NOT EXISTS fence (id INTEGER PRIMARY KEY, token INTEGER NOT NULL, owner TEXT NOT NULL)")
        metadata.execute("INSERT OR IGNORE INTO fence VALUES (1,0,'')")
        owner = uuid4().hex
        metadata.execute("UPDATE fence SET token=token+1, owner=? WHERE id=1", (owner,))
        token = int(metadata.execute("SELECT token FROM fence WHERE id=1").fetchone()[0])
        metadata.commit()
        _local.held = (key, token)
        yield token
    finally:
        _local.held = None
        if metadata is not None:
            metadata.close()
        gate.rollback()
        gate.close()


def current_fence() -> int | None:
    held = getattr(_local, "held", None)
    return held[1] if held else None


def fenced_mutation(func):
    @wraps(func)
    def wrapped(*args, **kwargs):
        with writer_lease():
            return func(*args, **kwargs)
    return wrapped

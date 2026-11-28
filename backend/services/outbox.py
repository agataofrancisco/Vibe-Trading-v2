from __future__ import annotations

"""Durable outbox for SQLite→PostgreSQL outcome replication.

Implements the outbox pattern required by ``persist-outcomes-and-calibration``
(P0, G1/G3):

* Every closed-trade outcome is first written to a local SQLite outbox table
  (``outbox``) with state ``PENDING``.
* A background worker replicates rows to PostgreSQL (Jev outcomes table),
  marking them ``SENT`` on success or ``FAILED`` on error.
* Replication is idempotent: PostgreSQL uses ``ON CONFLICT`` on a durable
  outcome identity so retries never duplicate.
* Deduplication key: ``environment + account + broker_position_id/deal_id +
  close_sequence``.
* Expired/mature outcomes are only usable once ``available_at`` <= decision
  time, preventing leakage into Jev ``recent_expectancy``.
"""

import hashlib
import json
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Callable, Optional

from backend.core.clock import Clock, resolve_clock
from backend.storage.db import SQLiteBusyError, get_db


class OutboxError(RuntimeError):
    """Raised when outbox operations fail."""


@dataclass(frozen=True)
class OutboxRecord:
    """A durable outbox record for outcome replication."""

    id: int
    outcome_id: str
    environment: str
    account_id: str
    symbol: str
    broker_position_id: Optional[str]
    deal_id: Optional[str]
    close_sequence: int
    payload: str  # JSON
    state: str  # PENDING | SENT | FAILED | EXPIRED
    created_at: datetime
    updated_at: datetime
    available_at: datetime
    attempts: int
    last_error: Optional[str] = None


def _outcome_identity_hash(
    *,
    environment: str,
    account_id: str,
    symbol: str,
    broker_position_id: Optional[str],
    deal_id: Optional[str],
    close_sequence: int,
) -> str:
    """Stable hash of the outcome identity for dedup."""
    raw = "|".join(
        [
            environment.upper(),
            account_id.upper(),
            symbol.upper(),
            str(broker_position_id or ""),
            str(deal_id or ""),
            str(close_sequence),
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _now(clock: Clock | None = None) -> datetime:
    return resolve_clock(clock).now()


class OutboxStore:
    """Thread-safe SQLite outbox for durable outcome replication."""

    def __init__(self, db_path: Optional[str] = None, clock: Clock | None = None) -> None:
        from backend.config import SETTINGS

        self.db_path = db_path or str(SETTINGS.db_path)
        self._lock = threading.Lock()
        self._clock = resolve_clock(clock)
        self._ensure_schema()

    def _execute(self, sql: str, params: tuple = (), *, fetch: str = "none"):
        """Execute SQL within the get_db() context manager."""
        with get_db() as conn:
            cur = conn.execute(sql, params)
            if fetch == "one":
                result = cur.fetchone()
            elif fetch == "all":
                result = cur.fetchall()
            else:
                result = cur.lastrowid
            return result

    def _ensure_schema(self) -> None:
        with self._lock:
            self._execute(
                """
                CREATE TABLE IF NOT EXISTS outbox (
                    id               INTEGER PRIMARY KEY AUTOINCREMENT,
                    outcome_id       TEXT NOT NULL UNIQUE,
                    environment      TEXT NOT NULL,
                    account_id       TEXT NOT NULL,
                    symbol           TEXT NOT NULL,
                    broker_position_id TEXT,
                    deal_id          TEXT,
                    close_sequence   INTEGER NOT NULL DEFAULT 0,
                    payload          TEXT NOT NULL,
                    state            TEXT NOT NULL DEFAULT 'PENDING',
                    created_at       TEXT NOT NULL,
                    updated_at       TEXT NOT NULL,
                    available_at     TEXT NOT NULL,
                    attempts         INTEGER NOT NULL DEFAULT 0,
                    last_error       TEXT
                )
                """
            )
            self._execute(
                """
                CREATE INDEX IF NOT EXISTS idx_outbox_state_created
                    ON outbox(state, created_at)
                """
            )
            self._execute(
                """
                CREATE INDEX IF NOT EXISTS idx_outbox_identity
                    ON outbox(environment, account_id, symbol,
                              broker_position_id, deal_id, close_sequence)
                """
            )

    def record_outcome(
        self,
        *,
        environment: str,
        account_id: str,
        symbol: str,
        broker_position_id: Optional[str],
        deal_id: Optional[str],
        close_sequence: int,
        payload: dict[str, Any],
        available_at: datetime,
        ttl_seconds: float = 86400.0 * 7.0,
    ) -> OutboxRecord:
        """Record a new outcome in the outbox with state PENDING.

        Idempotent: if an identical identity already exists in PENDING/SENT,
        returns the existing record instead of duplicating.
        """
        environment = environment.upper()
        account_id = account_id.upper()
        symbol = symbol.upper()
        outcome_id = _outcome_identity_hash(
            environment=environment,
            account_id=account_id,
            symbol=symbol,
            broker_position_id=broker_position_id,
            deal_id=deal_id,
            close_sequence=close_sequence,
        )
        payload_json = json.dumps(payload, sort_keys=True)
        now = _now(self._clock)

        with self._lock:
            # Idempotency: check for existing identity
            row = self._execute(
                """
                SELECT id, outcome_id, environment, account_id, symbol,
                       broker_position_id, deal_id, close_sequence, payload,
                       state, created_at, updated_at, available_at, attempts,
                       last_error
                FROM outbox
                WHERE environment = ? AND account_id = ? AND symbol = ?
                  AND COALESCE(broker_position_id, '') = COALESCE(?, '')
                  AND COALESCE(deal_id, '') = COALESCE(?, '')
                  AND close_sequence = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (
                    environment,
                    account_id,
                    symbol,
                    broker_position_id or "",
                    deal_id or "",
                    close_sequence,
                ),
                fetch="one",
            )
            if row is not None:
                return OutboxRecord(
                    id=row[0],
                    outcome_id=row[1],
                    environment=row[2],
                    account_id=row[3],
                    symbol=row[4],
                    broker_position_id=row[5],
                    deal_id=row[6],
                    close_sequence=row[7],
                    payload=row[8],
                    state=row[9],
                    created_at=datetime.fromisoformat(row[10]),
                    updated_at=datetime.fromisoformat(row[11]),
                    available_at=datetime.fromisoformat(row[12]),
                    attempts=row[13],
                    last_error=row[14],
                )

            new_id = self._execute(
                """
                INSERT INTO outbox
                    (outcome_id, environment, account_id, symbol,
                     broker_position_id, deal_id, close_sequence, payload,
                     state, created_at, updated_at, available_at, attempts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?, ?, ?, 0)
                """,
                (
                    outcome_id,
                    environment,
                    account_id,
                    symbol,
                    broker_position_id,
                    deal_id,
                    close_sequence,
                    payload_json,
                    now.isoformat(),
                    now.isoformat(),
                    available_at.isoformat(),
                ),
            )
            return OutboxRecord(
                id=new_id,
                outcome_id=outcome_id,
                environment=environment,
                account_id=account_id,
                symbol=symbol,
                broker_position_id=broker_position_id,
                deal_id=deal_id,
                close_sequence=close_sequence,
                payload=payload_json,
                state="PENDING",
                created_at=now,
                updated_at=now,
                available_at=available_at,
                attempts=0,
            )

    def list_pending(
        self,
        *,
        limit: int = 100,
        max_attempts: int = 10,
    ) -> list[OutboxRecord]:
        """List PENDING records whose available_at has passed and attempts < max."""
        now = _now(self._clock)
        with self._lock:
            rows = self._execute(
                """
                SELECT id, outcome_id, environment, account_id, symbol,
                       broker_position_id, deal_id, close_sequence, payload,
                       state, created_at, updated_at, available_at, attempts,
                       last_error
                FROM outbox
                WHERE state = 'PENDING'
                  AND available_at <= ?
                  AND attempts < ?
                ORDER BY created_at ASC
                LIMIT ?
                """,
                (now.isoformat(), max_attempts, limit),
                fetch="all",
            )
            return [
                OutboxRecord(
                    id=r[0],
                    outcome_id=r[1],
                    environment=r[2],
                    account_id=r[3],
                    symbol=r[4],
                    broker_position_id=r[5],
                    deal_id=r[6],
                    close_sequence=r[7],
                    payload=r[8],
                    state=r[9],
                    created_at=datetime.fromisoformat(r[10]),
                    updated_at=datetime.fromisoformat(r[11]),
                    available_at=datetime.fromisoformat(r[12]),
                    attempts=r[13],
                    last_error=r[14],
                )
                for r in rows
            ]

    def mark_sent(self, *, record_id: int) -> None:
        """Mark a record as SENT (replicated to PostgreSQL)."""
        with self._lock:
            self._execute(
                """
                UPDATE outbox
                SET state = 'SENT', updated_at = ?
                WHERE id = ? AND state = 'PENDING'
                """,
                (_now(self._clock).isoformat(), record_id),
            )

    def mark_failed(self, *, record_id: int, error: str) -> None:
        """Mark a record as FAILED and increment attempts."""
        with self._lock:
            self._execute(
                """
                UPDATE outbox
                SET state = 'FAILED', updated_at = ?, attempts = attempts + 1,
                    last_error = ?
                WHERE id = ? AND state = 'PENDING'
                """,
                (_now(self._clock).isoformat(), error[:500], record_id),
            )

    def mark_expired(self) -> list[str]:
        """Mark PENDING records whose available_at is far in the past as EXPIRED.

        Returns list of outcome_ids that were expired.
        """
        now = _now(self._clock)
        cutoff = now - timedelta(days=30)
        with self._lock:
            rows = self._execute(
                """
                SELECT id, outcome_id FROM outbox
                WHERE state = 'PENDING' AND available_at <= ?
                """,
                (cutoff.isoformat(),),
                fetch="all",
            )
            ids = [r[0] for r in rows]
            outcome_ids = [r[1] for r in rows]
            for rid in ids:
                self._execute(
                    """
                    UPDATE outbox
                    SET state = 'EXPIRED', updated_at = ?
                    WHERE id = ?
                    """,
                    (_now(self._clock).isoformat(), rid),
                )
            return outcome_ids

    def snapshot(self) -> list[OutboxRecord]:
        """Return all outbox records (for auditing)."""
        with self._lock:
            rows = self._execute(
                """
                SELECT id, outcome_id, environment, account_id, symbol,
                       broker_position_id, deal_id, close_sequence, payload,
                       state, created_at, updated_at, available_at, attempts,
                       last_error
                FROM outbox
                ORDER BY created_at DESC
                """,
                fetch="all",
            )
            return [
                OutboxRecord(
                    id=r[0],
                    outcome_id=r[1],
                    environment=r[2],
                    account_id=r[3],
                    symbol=r[4],
                    broker_position_id=r[5],
                    deal_id=r[6],
                    close_sequence=r[7],
                    payload=r[8],
                    state=r[9],
                    created_at=datetime.fromisoformat(r[10]),
                    updated_at=datetime.fromisoformat(r[11]),
                    available_at=datetime.fromisoformat(r[12]),
                    attempts=r[13],
                    last_error=r[14],
                )
                for r in rows
            ]


class OutboxReplicator:
    """Replicates outbox records to PostgreSQL via a caller-supplied sink."""

    def __init__(
        self,
        store: OutboxStore,
        *,
        sink: Callable[[dict[str, Any]], None],
        poll_interval_seconds: float = 5.0,
    ) -> None:
        self.store = store
        self.sink = sink
        self.poll_interval_seconds = poll_interval_seconds
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self, *, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._replicate_once()
            except Exception:  # pragma: no cover - defensive
                pass
            self._stop.wait(self.poll_interval_seconds)

    def _replicate_once(self) -> None:
        pending = self.store.list_pending(limit=50)
        for record in pending:
            try:
                payload = json.loads(record.payload)
                self.sink(payload)
                self.store.mark_sent(record_id=record.id)
            except Exception as exc:  # pragma: no cover - defensive
                self.store.mark_failed(record_id=record.id, error=str(exc))


# Default singleton store used by the runtime.
default_store = OutboxStore()


__all__ = [
    "OutboxError",
    "OutboxRecord",
    "OutboxStore",
    "OutboxReplicator",
    "default_store",
    "_outcome_identity_hash",
]

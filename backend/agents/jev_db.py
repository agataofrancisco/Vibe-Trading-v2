from __future__ import annotations

"""Jev Learning Store — PostgreSQL backend for closed-trade outcomes.

The Jev System One score is deliberately deterministic and price-free.  To let
it "learn" without leaking future information, we persist closed-trade outcomes
(agent, symbol, pnl_r, jev_probability, recommendation, closed_at) in
PostgreSQL and query them *only* from bars that closed **before** the current
decision bar.  The result is fed back as ``recent_expectancy`` into the Jev
context so the model can size down after a losing streak and size up after a
winning one.

If ``psycopg2`` is not installed or the database is unreachable, the store
degrades gracefully to an in-memory fallback so the rest of the system keeps
working.
"""

import os
import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class JevTradeOutcome:
    agent: str
    symbol: str
    timeframe: str
    direction: str
    pnl_r: float
    jev_probability: float
    jev_recommendation: str
    size_multiplier: float
    closed_at: datetime


class _FallbackStore:
    """Thread-safe in-memory fallback when PostgreSQL is unavailable."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rows: list[JevTradeOutcome] = []

    def ensure_schema(self) -> None:
        return None

    def record_outcome(self, outcome: JevTradeOutcome) -> None:
        with self._lock:
            self._rows.append(outcome)

    def recent_expectancy(
        self,
        agent: str,
        symbol: str,
        *,
        before: datetime | None = None,
        limit: int = 50,
    ) -> float | None:
        with self._lock:
            rows = [
                r
                for r in self._rows
                if r.agent == agent and r.symbol == symbol and (before is None or r.closed_at < before)
            ]
        rows.sort(key=lambda r: r.closed_at, reverse=True)
        rows = rows[:limit]
        if not rows:
            return None
        return sum(r.pnl_r for r in rows) / len(rows)


class JevStore:
    """PostgreSQL-backed store with an in-memory fallback."""

    def __init__(self, database_url: str | None = None, *, allow_remote: bool = True) -> None:
        self.database_url = (database_url or os.environ.get("DATABASE_URL")) if allow_remote else None
        self._psycopg2: Any = None
        self._conn: Any = None
        self._fallback = _FallbackStore()
        self._use_fallback = True
        self._connect()

    # ------------------------------------------------------------------ connect

    def _connect(self) -> None:
        if not self.database_url:
            return
        try:
            import psycopg2  # type: ignore

            self._psycopg2 = psycopg2
            self._conn = psycopg2.connect(self.database_url)
            self._conn.autocommit = True
            self._use_fallback = False
        except Exception:  # pragma: no cover - depends on environment
            # psycopg2 missing, DB unreachable, ssl issues, etc.  Keep running.
            self._psycopg2 = None
            self._conn = None
            self._use_fallback = True

    def _cursor(self) -> Any:
        if self._use_fallback or self._conn is None:
            raise RuntimeError("PostgreSQL unavailable; using fallback.")
        return self._conn.cursor()

    # ------------------------------------------------------------------ schema

    def ensure_schema(self) -> None:
        if self._use_fallback:
            self._fallback.ensure_schema()
            return
        try:
            with self._cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS jev_trade_outcomes (
                        id               SERIAL PRIMARY KEY,
                        agent            TEXT NOT NULL,
                        symbol           TEXT NOT NULL,
                        timeframe        TEXT NOT NULL,
                        direction        TEXT NOT NULL,
                        pnl_r            DOUBLE PRECISION NOT NULL,
                        jev_probability  DOUBLE PRECISION NOT NULL,
                        jev_recommendation TEXT NOT NULL,
                        size_multiplier  DOUBLE PRECISION NOT NULL,
                        closed_at        TIMESTAMPTZ NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_jev_outcomes_agent_symbol_closed
                        ON jev_trade_outcomes (agent, symbol, closed_at DESC);
                    """
                )
        except Exception:  # pragma: no cover - depends on environment
            self._use_fallback = True
            self._fallback.ensure_schema()

    # ------------------------------------------------------------------ write

    def record_outcome(self, outcome: JevTradeOutcome) -> None:
        if self._use_fallback:
            self._fallback.record_outcome(outcome)
            return
        try:
            with self._cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO jev_trade_outcomes
                        (agent, symbol, timeframe, direction, pnl_r,
                         jev_probability, jev_recommendation, size_multiplier, closed_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        outcome.agent,
                        outcome.symbol,
                        outcome.timeframe,
                        outcome.direction,
                        float(outcome.pnl_r),
                        float(outcome.jev_probability),
                        outcome.jev_recommendation,
                        float(outcome.size_multiplier),
                        outcome.closed_at,
                    ),
                )
        except Exception:  # pragma: no cover - depends on environment
            self._use_fallback = True
            self._fallback.record_outcome(outcome)

    # ------------------------------------------------------------------ read

    def recent_expectancy(
        self,
        agent: str,
        symbol: str,
        *,
        before: datetime | None = None,
        limit: int = 50,
    ) -> float | None:
        """Average pnl_r of closed trades for this agent/symbol strictly before ``before``.

        Returns ``None`` when there is no usable history (Jev then stays neutral).
        """

        if self._use_fallback:
            return self._fallback.recent_expectancy(
                agent=agent, symbol=symbol, before=before, limit=limit
            )
        try:
            with self._cursor() as cur:
                if before is None:
                    cur.execute(
                        """
                        SELECT pnl_r FROM jev_trade_outcomes
                        WHERE agent = %s AND symbol = %s
                        ORDER BY closed_at DESC
                        LIMIT %s
                        """,
                        (agent, symbol, limit),
                    )
                else:
                    cur.execute(
                        """
                        SELECT pnl_r FROM jev_trade_outcomes
                        WHERE agent = %s AND symbol = %s AND closed_at < %s
                        ORDER BY closed_at DESC
                        LIMIT %s
                        """,
                        (agent, symbol, before, limit),
                    )
            rows = [float(row[0]) for row in cur.fetchall()]
        except Exception:  # pragma: no cover - depends on environment
            self._use_fallback = True
            return self._fallback.recent_expectancy(
                agent=agent, symbol=symbol, before=before, limit=limit
            )
        if not rows:
            return None
        return sum(rows) / len(rows)

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None


__all__ = ["JevStore", "JevTradeOutcome"]

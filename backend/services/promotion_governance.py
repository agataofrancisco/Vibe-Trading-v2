from __future__ import annotations

"""Promotion governance for research strategies (secure-research-and-promotion).

Tracks promotions of generated strategies from research to the trusted runtime.
Every promotion is recorded with operator, reason, SHA-256, window, metrics
and policy version. A strategy without a promotion record is not eligible.
"""

import hashlib
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Optional

from backend.core.clock import Clock, resolve_clock


class PromotionError(RuntimeError):
    """Raised when a promotion cannot be performed."""


@dataclass(frozen=True)
class PromotionRecord:
    """A recorded promotion of a strategy version."""

    version: str
    strategy_id: str
    source_hash: str
    operator: str
    reason: str
    window: str  # e.g. "2026-01-01 to 2026-01-31"
    metrics: dict[str, Any]  # performance metrics at promotion time
    policy_version: str  # version of the policy used
    promoted_at: datetime
    is_eligible: bool = True  # whether this promotion is still valid


@dataclass
class PromotionStore:
    """Persistent store for promotion records."""

    def __init__(self, db_path: str | None = None) -> None:
        from backend.config import SETTINGS

        self.db_path = db_path or str(SETTINGS.db_path)
        self._lock = threading.Lock()
        self._ensure_schema()

    def _execute(self, sql: str, params: tuple = (), *, fetch: str = "none"):
        import sqlite3

        conn = sqlite3.connect(self.db_path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            cur = conn.execute(sql, params)
            conn.commit()
            if fetch == "one":
                result = cur.fetchone()
            elif fetch == "all":
                result = cur.fetchall()
            else:
                result = cur.lastrowid
            return result
        finally:
            conn.close()

    def _ensure_schema(self) -> None:
        with self._lock:
            self._execute(
                """
                CREATE TABLE IF NOT EXISTS strategy_promotions (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    version       TEXT NOT NULL,
                    strategy_id   TEXT NOT NULL,
                    source_hash   TEXT NOT NULL,
                    operator      TEXT NOT NULL,
                    reason        TEXT NOT NULL,
                    window        TEXT NOT NULL,
                    metrics       TEXT NOT NULL,
                    policy_version TEXT NOT NULL,
                    promoted_at   TEXT NOT NULL,
                    is_eligible   INTEGER NOT NULL DEFAULT 1
                )
                """
            )
            self._execute(
                """
                CREATE INDEX IF NOT EXISTS idx_promotions_strategy
                    ON strategy_promotions(strategy_id, version)
                """
            )
            self._execute(
                """
                CREATE INDEX IF NOT EXISTS idx_promotions_eligible
                    ON strategy_promotions(is_eligible)
                """
            )

    def record_promotion(
        self,
        *,
        version: str,
        strategy_id: str,
        source_hash: str,
        operator: str,
        reason: str,
        window: str,
        metrics: dict[str, Any],
        policy_version: str,
        clock: Clock | None = None,
    ) -> PromotionRecord:
        """Record a promotion. Returns the PromotionRecord."""
        import json

        now = resolve_clock(clock).now()
        metrics_json = json.dumps(metrics, sort_keys=True)

        with self._lock:
            id_ = self._execute(
                """
                INSERT INTO strategy_promotions
                    (version, strategy_id, source_hash, operator, reason,
                     window, metrics, policy_version, promoted_at, is_eligible)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (
                    version,
                    strategy_id,
                    source_hash,
                    operator,
                    reason,
                    window,
                    metrics_json,
                    policy_version,
                    now.isoformat(),
                ),
            )

        return PromotionRecord(
            version=version,
            strategy_id=strategy_id,
            source_hash=source_hash,
            operator=operator,
            reason=reason,
            window=window,
            metrics=metrics,
            policy_version=policy_version,
            promoted_at=now,
            is_eligible=True,
        )

    def is_eligible(
        self,
        *,
        strategy_id: str,
        version: str,
        source_hash: str | None = None,
    ) -> bool:
        """Check if a strategy version is eligible (promoted and not revoked).

        If source_hash is provided, it must match the recorded hash.
        """
        with self._lock:
            row = self._execute(
                """
                SELECT source_hash, is_eligible
                FROM strategy_promotions
                WHERE strategy_id = ? AND version = ?
                ORDER BY promoted_at DESC
                LIMIT 1
                """,
                (strategy_id, version),
                fetch="one",
            )

        if row is None:
            return False

        recorded_hash, is_eligible = row[0], bool(row[1])
        if not is_eligible:
            return False

        if source_hash is not None and recorded_hash != source_hash:
            return False

        return True

    def revoke(
        self,
        *,
        strategy_id: str,
        version: str,
        operator: str,
        reason: str,
    ) -> None:
        """Revoke a promotion (mark as ineligible)."""
        with self._lock:
            self._execute(
                """
                UPDATE strategy_promotions
                SET is_eligible = 0
                WHERE strategy_id = ? AND version = ? AND is_eligible = 1
                """,
                (strategy_id, version),
            )

    def get_latest(
        self,
        *,
        strategy_id: str,
    ) -> Optional[PromotionRecord]:
        """Get the latest promotion record for a strategy."""
        with self._lock:
            row = self._execute(
                """
                SELECT version, source_hash, operator, reason, window,
                       metrics, policy_version, promoted_at, is_eligible
                FROM strategy_promotions
                WHERE strategy_id = ?
                ORDER BY promoted_at DESC
                LIMIT 1
                """,
                (strategy_id,),
                fetch="one",
            )

        if row is None:
            return None

        import json

        return PromotionRecord(
            version=row[0],
            strategy_id=strategy_id,
            source_hash=row[1],
            operator=row[2],
            reason=row[3],
            window=row[4],
            metrics=json.loads(row[5]),
            policy_version=row[6],
            promoted_at=datetime.fromisoformat(row[7]),
            is_eligible=bool(row[8]),
        )

    def list_promotions(
        self,
        *,
        strategy_id: str | None = None,
    ) -> list[PromotionRecord]:
        """List all promotion records, optionally filtered by strategy."""
        import json

        with self._lock:
            if strategy_id:
                rows = self._execute(
                    """
                    SELECT version, strategy_id, source_hash, operator, reason,
                           window, metrics, policy_version, promoted_at,
                           is_eligible
                    FROM strategy_promotions
                    WHERE strategy_id = ?
                    ORDER BY promoted_at DESC
                    """,
                    (strategy_id,),
                    fetch="all",
                )
            else:
                rows = self._execute(
                    """
                    SELECT version, strategy_id, source_hash, operator, reason,
                           window, metrics, policy_version, promoted_at,
                           is_eligible
                    FROM strategy_promotions
                    ORDER BY promoted_at DESC
                    """,
                    fetch="all",
                )

        records = []
        for row in rows:
            records.append(
                PromotionRecord(
                    version=row[0],
                    strategy_id=row[1],
                    source_hash=row[2],
                    operator=row[3],
                    reason=row[4],
                    window=row[5],
                    metrics=json.loads(row[6]),
                    policy_version=row[7],
                    promoted_at=datetime.fromisoformat(row[8]),
                    is_eligible=bool(row[9]),
                )
            )
        return records


# Singleton promotion store
promotion_store = PromotionStore()


def promote_strategy(
    *,
    strategy_id: str,
    version: str,
    source_hash: str,
    operator: str,
    reason: str,
    window: str,
    metrics: dict[str, Any],
    policy_version: str,
) -> PromotionRecord:
    """Promote a strategy version to the trusted runtime.

    Records the promotion with full audit trail. Does NOT auto-promote -
    explicit call required.
    """
    return promotion_store.record_promotion(
        version=version,
        strategy_id=strategy_id,
        source_hash=source_hash,
        operator=operator,
        reason=reason,
        window=window,
        metrics=metrics,
        policy_version=policy_version,
    )


def is_strategy_eligible(
    *,
    strategy_id: str,
    version: str,
    source_hash: str | None = None,
) -> bool:
    """Check if a strategy version is eligible for execution."""
    return promotion_store.is_eligible(
        strategy_id=strategy_id, version=version, source_hash=source_hash
    )


def revoke_strategy_promotion(
    *,
    strategy_id: str,
    version: str,
    operator: str,
    reason: str,
) -> None:
    """Revoke a strategy promotion."""
    promotion_store.revoke(
        strategy_id=strategy_id,
        version=version,
        operator=operator,
        reason=reason,
    )


__all__ = [
    "PromotionError",
    "PromotionRecord",
    "PromotionStore",
    "promotion_store",
    "promote_strategy",
    "is_strategy_eligible",
    "revoke_strategy_promotion",
]

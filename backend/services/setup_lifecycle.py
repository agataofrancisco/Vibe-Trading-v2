from __future__ import annotations

"""Durable opportunity identity and lifecycle.

One market opportunity may be observed on many consecutive bars, but it may
create only one Signal/Intent/Position.  Re-entry is a separate, explicitly
versioned event after the prior lifecycle is terminal.
"""

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any

from backend.domain.agent_models import TradeProposal
from backend.domain.models import utcnow_naive
from backend.storage.db import get_db


class SetupState(str, Enum):
    PATTERN = "PATTERN"
    SETUP = "SETUP"
    SIGNAL = "SIGNAL"
    INTENT = "INTENT"
    POSITION = "POSITION"
    EXPIRED = "EXPIRED"
    INVALIDATED = "INVALIDATED"
    CLOSED = "CLOSED"


_TRANSITIONS = {
    SetupState.PATTERN: {SetupState.SETUP, SetupState.INVALIDATED},
    SetupState.SETUP: {SetupState.SIGNAL, SetupState.EXPIRED, SetupState.INVALIDATED},
    SetupState.SIGNAL: {SetupState.INTENT, SetupState.EXPIRED, SetupState.INVALIDATED},
    SetupState.INTENT: {SetupState.POSITION, SetupState.EXPIRED, SetupState.INVALIDATED},
    SetupState.POSITION: {SetupState.CLOSED},
    SetupState.EXPIRED: set(),
    SetupState.INVALIDATED: set(),
    SetupState.CLOSED: set(),
}
_ACTIVE = {SetupState.SETUP, SetupState.SIGNAL, SetupState.INTENT, SetupState.POSITION}


def setup_identity_for_proposal(proposal: TradeProposal) -> str:
    """Stable opportunity key, deliberately independent of observation bar."""

    explicit = proposal.context.get("setup_id")
    if explicit:
        return str(explicit)
    anchors = proposal.context.get("setup_anchors") or {
        "entry": round(float(proposal.entry), 8),
        "stop": round(float(proposal.stop_loss), 8),
        "target": round(float(proposal.take_profit), 8),
    }
    payload = {
        "agent": proposal.agent,
        "symbol": proposal.symbol.upper(),
        "timeframe": proposal.timeframe.upper(),
        "direction": proposal.direction,
        "strategy_id": proposal.strategy_id or proposal.agent,
        "strategy_version": proposal.strategy_version or "unversioned",
        "anchors": anchors,
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:24]
    return f"setup_{digest}"


@dataclass(frozen=True)
class SetupClaim:
    accepted: bool
    setup_id: str
    state: SetupState
    reason: str
    reentry_sequence: int = 0


class SetupLifecycleStore:
    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else None
        self._ensure_schema()

    def _connect(self):
        if self.db_path is None:
            return get_db()

        class _Context:
            def __init__(self, path: Path):
                path.parent.mkdir(parents=True, exist_ok=True)
                self.connection = sqlite3.connect(path)
                self.connection.row_factory = sqlite3.Row

            def __enter__(self):
                return self.connection

            def __exit__(self, exc_type, exc, tb):
                if exc_type is None:
                    self.connection.commit()
                else:
                    self.connection.rollback()
                self.connection.close()

        return _Context(self.db_path)

    def _ensure_schema(self) -> None:
        with self._connect() as db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS setup_lifecycles (
                    setup_id TEXT PRIMARY KEY,
                    opportunity_key TEXT NOT NULL,
                    state TEXT NOT NULL,
                    reentry_sequence INTEGER NOT NULL DEFAULT 0,
                    reentry_rule_version TEXT,
                    expires_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_setup_opportunity ON setup_lifecycles(opportunity_key, reentry_sequence)"
            )
            db.commit()

    def claim_signal(
        self,
        opportunity_key: str,
        *,
        expires_at: datetime | None = None,
        now: datetime | None = None,
    ) -> SetupClaim:
        current_time = now or utcnow_naive()
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM setup_lifecycles WHERE opportunity_key=? ORDER BY reentry_sequence DESC",
                (opportunity_key,),
            ).fetchall()
            for row in rows:
                state = SetupState(row["state"])
                expiry = datetime.fromisoformat(row["expires_at"]) if row["expires_at"] else None
                if expiry is not None and expiry <= current_time and state in _ACTIVE:
                    db.execute(
                        "UPDATE setup_lifecycles SET state=?, updated_at=? WHERE setup_id=?",
                        (SetupState.EXPIRED.value, current_time.isoformat(), row["setup_id"]),
                    )
                    continue
                if state == SetupState.PATTERN:
                    db.commit()
                    return SetupClaim(False, row["setup_id"], state, "pattern_not_promoted", row["reentry_sequence"])
                if state == SetupState.SETUP:
                    db.execute(
                        "UPDATE setup_lifecycles SET state=?, expires_at=?, updated_at=? WHERE setup_id=?",
                        (
                            SetupState.SIGNAL.value,
                            expires_at.isoformat() if expires_at else row["expires_at"],
                            current_time.isoformat(),
                            row["setup_id"],
                        ),
                    )
                    db.commit()
                    return SetupClaim(True, row["setup_id"], SetupState.SIGNAL, "claimed", row["reentry_sequence"])
                if state in _ACTIVE:
                    db.commit()
                    return SetupClaim(False, row["setup_id"], state, "duplicate_active_setup", row["reentry_sequence"])
            setup_id = opportunity_key
            created = current_time.isoformat()
            db.execute(
                "INSERT OR IGNORE INTO setup_lifecycles "
                "(setup_id, opportunity_key, state, reentry_sequence, expires_at, created_at, updated_at) "
                "VALUES (?, ?, ?, 0, ?, ?, ?)",
                (setup_id, opportunity_key, SetupState.SIGNAL.value, expires_at.isoformat() if expires_at else None, created, created),
            )
            row = db.execute("SELECT state FROM setup_lifecycles WHERE setup_id=?", (setup_id,)).fetchone()
            db.commit()
            accepted = row is not None and row["state"] == SetupState.SIGNAL.value
            return SetupClaim(accepted, setup_id, SetupState(row["state"]), "claimed" if accepted else "duplicate")

    def observe_pattern(self, opportunity_key: str, *, now: datetime | None = None) -> SetupClaim:
        current_time = now or utcnow_naive()
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM setup_lifecycles WHERE opportunity_key=? ORDER BY reentry_sequence DESC LIMIT 1",
                (opportunity_key,),
            ).fetchone()
            if row is not None:
                state = SetupState(row["state"])
                return SetupClaim(False, row["setup_id"], state, "already_observed", row["reentry_sequence"])
            stamp = current_time.isoformat()
            db.execute(
                "INSERT INTO setup_lifecycles "
                "(setup_id, opportunity_key, state, reentry_sequence, created_at, updated_at) "
                "VALUES (?, ?, ?, 0, ?, ?)",
                (opportunity_key, opportunity_key, SetupState.PATTERN.value, stamp, stamp),
            )
            db.commit()
            return SetupClaim(True, opportunity_key, SetupState.PATTERN, "pattern_observed")

    def promote_setup(
        self,
        setup_id: str,
        *,
        expires_at: datetime | None = None,
        now: datetime | None = None,
    ) -> None:
        self.transition(setup_id, SetupState.SETUP, now=now)
        if expires_at is not None:
            with self._connect() as db:
                db.execute(
                    "UPDATE setup_lifecycles SET expires_at=? WHERE setup_id=?",
                    (expires_at.isoformat(), setup_id),
                )
                db.commit()

    def transition(self, setup_id: str, to_state: SetupState, *, now: datetime | None = None) -> None:
        current_time = now or utcnow_naive()
        with self._connect() as db:
            row = db.execute("SELECT state FROM setup_lifecycles WHERE setup_id=?", (setup_id,)).fetchone()
            if row is None:
                raise KeyError(setup_id)
            current = SetupState(row["state"])
            if to_state not in _TRANSITIONS[current]:
                raise ValueError(f"Invalid setup transition: {current.value} -> {to_state.value}")
            db.execute(
                "UPDATE setup_lifecycles SET state=?, updated_at=? WHERE setup_id=?",
                (to_state.value, current_time.isoformat(), setup_id),
            )
            db.commit()

    def authorize_reentry(
        self,
        opportunity_key: str,
        *,
        rule_version: str,
        now: datetime | None = None,
    ) -> SetupClaim:
        if not str(rule_version).strip():
            raise ValueError("Re-entry requires a non-empty versioned rule.")
        current_time = now or utcnow_naive()
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM setup_lifecycles WHERE opportunity_key=? ORDER BY reentry_sequence DESC LIMIT 1",
                (opportunity_key,),
            ).fetchone()
            if row is None or SetupState(row["state"]) not in {
                SetupState.CLOSED, SetupState.EXPIRED, SetupState.INVALIDATED
            }:
                return SetupClaim(False, opportunity_key, SetupState.SIGNAL, "prior_setup_not_terminal")
            sequence = int(row["reentry_sequence"]) + 1
            setup_id = f"{opportunity_key}:r{sequence}"
            stamp = current_time.isoformat()
            db.execute(
                "INSERT INTO setup_lifecycles "
                "(setup_id, opportunity_key, state, reentry_sequence, reentry_rule_version, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (setup_id, opportunity_key, SetupState.SIGNAL.value, sequence, rule_version, stamp, stamp),
            )
            db.commit()
            return SetupClaim(True, setup_id, SetupState.SIGNAL, "reentry_authorized", sequence)

    def get(self, setup_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM setup_lifecycles WHERE setup_id=?", (setup_id,)).fetchone()
            return dict(row) if row is not None else None


__all__ = [
    "SetupState",
    "SetupClaim",
    "SetupLifecycleStore",
    "setup_identity_for_proposal",
]

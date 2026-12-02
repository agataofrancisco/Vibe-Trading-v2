"""Isolated, durable SQLite storage for Crypto paper wallets and journals."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterator


class CryptoPaperStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path or os.getenv("CRYPTO_PAPER_DB", "backend/data/crypto_paper.db"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS crypto_paper_wallets (
                    wallet_id TEXT PRIMARY KEY,
                    market TEXT NOT NULL,
                    instrument TEXT NOT NULL,
                    starting_cash TEXT NOT NULL,
                    cash TEXT NOT NULL,
                    peak_equity TEXT NOT NULL,
                    created_ms INTEGER NOT NULL,
                    last_processed_ms INTEGER NOT NULL DEFAULT 0,
                    pending_action_json TEXT
                );
                CREATE TABLE IF NOT EXISTS crypto_paper_positions (
                    wallet_id TEXT PRIMARY KEY REFERENCES crypto_paper_wallets(wallet_id),
                    quantity TEXT NOT NULL,
                    entry_price TEXT NOT NULL,
                    stop_price TEXT NOT NULL,
                    setup_id TEXT NOT NULL,
                    opened_ms INTEGER NOT NULL,
                    entry_fee TEXT NOT NULL,
                    entry_slippage TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS crypto_paper_events (
                    event_id TEXT PRIMARY KEY,
                    wallet_id TEXT NOT NULL REFERENCES crypto_paper_wallets(wallet_id),
                    event_ms INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    status TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_crypto_paper_events_wallet_time
                    ON crypto_paper_events(wallet_id, event_ms);
                CREATE TABLE IF NOT EXISTS crypto_onchain_observations (
                    instrument TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    first_seen_ms INTEGER NOT NULL,
                    last_seen_ms INTEGER NOT NULL,
                    missing_since_ms INTEGER,
                    visible INTEGER NOT NULL,
                    last_signal TEXT NOT NULL,
                    last_reason TEXT NOT NULL,
                    latest_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_crypto_onchain_seen
                    ON crypto_onchain_observations(visible, last_seen_ms);
                CREATE TABLE IF NOT EXISTS crypto_paper_worker_lease (
                    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                    owner_id TEXT NOT NULL,
                    expires_ms INTEGER NOT NULL
                );
            """)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA busy_timeout = 5000")
        try:
            yield db
        finally:
            db.close()

    def create_wallet(self, *, wallet_id: str, market: str, instrument: str, initial_cash: Decimal,
                      created_ms: int) -> dict[str, Any]:
        if initial_cash not in {Decimal(1), Decimal(5), Decimal(10)}:
            raise ValueError("Crypto paper wallets must start at 1, 5 or 10 virtual USD.")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT * FROM crypto_paper_wallets WHERE wallet_id=?", (wallet_id,)).fetchone()
            if existing:
                if (existing["market"], existing["instrument"], Decimal(existing["starting_cash"])) != (
                    market, instrument, initial_cash
                ):
                    raise ValueError("wallet_id is already bound to another experiment")
            else:
                db.execute("""INSERT INTO crypto_paper_wallets
                    (wallet_id, market, instrument, starting_cash, cash, peak_equity, created_ms)
                    VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        wallet_id, market, instrument, str(initial_cash), str(initial_cash),
                        str(initial_cash), created_ms,
                    ))
            db.commit()
        return self.wallet(wallet_id)

    def wallet(self, wallet_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM crypto_paper_wallets WHERE wallet_id=?", (wallet_id,)).fetchone()
        if row is None:
            raise KeyError("crypto_wallet_not_found")
        result = dict(row)
        result["cash"] = Decimal(result["cash"])
        result["starting_cash"] = Decimal(result["starting_cash"])
        result["peak_equity"] = Decimal(result["peak_equity"])
        result["pending_action"] = json.loads(result.pop("pending_action_json") or "null")
        position = self.position(wallet_id)
        result["position"] = position
        return result

    def position(self, wallet_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM crypto_paper_positions WHERE wallet_id=?", (wallet_id,)).fetchone()
        if row is None:
            return None
        return {**dict(row), "quantity": Decimal(row["quantity"]), "entry_price": Decimal(row["entry_price"]),
                "stop_price": Decimal(row["stop_price"]), "entry_fee": Decimal(row["entry_fee"]),
                "entry_slippage": Decimal(row["entry_slippage"])}

    def record_decision(self, *, event_id: str, wallet_id: str, event_ms: int, kind: str,
                        status: str, reason: str, payload: dict[str, Any]) -> bool:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute("""INSERT OR IGNORE INTO crypto_paper_events
                (event_id, wallet_id, event_ms, kind, status, reason, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (event_id, wallet_id, event_ms, kind, status, reason,
                 json.dumps(payload, sort_keys=True, default=str)))
            db.commit()
            return cursor.rowcount == 1

    def open_position(self, *, event_id: str, wallet_id: str, event_ms: int, setup_id: str,
                      quantity: Decimal, raw_price: Decimal, fee: Decimal, slippage: Decimal,
                      stop_price: Decimal) -> bool:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM crypto_paper_events WHERE event_id=?", (event_id,)).fetchone():
                db.rollback()
                return False
            wallet = db.execute("SELECT cash FROM crypto_paper_wallets WHERE wallet_id=?", (wallet_id,)).fetchone()
            if wallet is None:
                raise KeyError("crypto_wallet_not_found")
            cash = Decimal(wallet["cash"])
            required = quantity * (raw_price + slippage) + fee
            if required > cash:
                db.rollback()
                raise ValueError("crypto_insufficient_funds_after_costs")
            if db.execute("SELECT 1 FROM crypto_paper_positions WHERE wallet_id=?", (wallet_id,)).fetchone():
                db.rollback()
                raise ValueError("crypto_position_already_open")
            fill_price = raw_price + slippage
            db.execute("UPDATE crypto_paper_wallets SET cash=? WHERE wallet_id=?", (str(cash - required), wallet_id))
            db.execute("""INSERT INTO crypto_paper_positions
                (wallet_id, quantity, entry_price, stop_price, setup_id, opened_ms, entry_fee, entry_slippage)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    wallet_id, str(quantity), str(fill_price), str(stop_price), setup_id,
                    event_ms, str(fee), str(slippage),
                ))
            db.execute("""INSERT INTO crypto_paper_events
                (event_id, wallet_id, event_ms, kind, status, reason, payload_json)
                VALUES (?, ?, ?, 'entry', 'filled', 'paper_fill_next_open', ?)""",
                (event_id, wallet_id, event_ms, json.dumps({"quantity": str(quantity), "raw_price": str(raw_price),
                                                            "fill_price": str(fill_price), "fee": str(fee),
                                                            "slippage": str(slippage), "setup_id": setup_id})))
            db.commit()
            return True

    def close_position(self, *, event_id: str, wallet_id: str, event_ms: int, raw_price: Decimal,
                       fee_rate: Decimal, slippage_rate: Decimal, reason: str) -> bool:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM crypto_paper_events WHERE event_id=?", (event_id,)).fetchone():
                db.rollback()
                return False
            position = db.execute("SELECT * FROM crypto_paper_positions WHERE wallet_id=?", (wallet_id,)).fetchone()
            wallet = db.execute("SELECT cash FROM crypto_paper_wallets WHERE wallet_id=?", (wallet_id,)).fetchone()
            if position is None or wallet is None:
                db.rollback()
                return False
            quantity = Decimal(position["quantity"])
            slippage = quantity * raw_price * slippage_rate
            fill_price = raw_price - slippage_rate * raw_price
            gross_proceeds = quantity * fill_price
            fee = gross_proceeds * fee_rate
            proceeds = gross_proceeds - fee
            new_cash = Decimal(wallet["cash"]) + proceeds
            db.execute("UPDATE crypto_paper_wallets SET cash=? WHERE wallet_id=?", (str(new_cash), wallet_id))
            db.execute("DELETE FROM crypto_paper_positions WHERE wallet_id=?", (wallet_id,))
            db.execute("""INSERT INTO crypto_paper_events
                (event_id, wallet_id, event_ms, kind, status, reason, payload_json)
                VALUES (?, ?, ?, 'exit', 'filled', ?, ?)""",
                (event_id, wallet_id, event_ms, reason,
                 json.dumps({"quantity": str(quantity), "raw_price": str(raw_price),
                             "fill_price": str(fill_price), "fee": str(fee), "slippage": str(slippage),
                             "entry_price": position["entry_price"], "setup_id": position["setup_id"]})))
            db.commit()
            return True

    def advance(self, *, wallet_id: str, last_processed_ms: int, pending_action: dict[str, Any] | None,
                marked_equity: Decimal) -> None:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT peak_equity, last_processed_ms FROM crypto_paper_wallets WHERE wallet_id=?",
                             (wallet_id,)).fetchone()
            if row is None:
                raise KeyError("crypto_wallet_not_found")
            peak = max(Decimal(row["peak_equity"]), marked_equity)
            db.execute("""UPDATE crypto_paper_wallets SET last_processed_ms=?, pending_action_json=?, peak_equity=?
                WHERE wallet_id=?""",
                (max(last_processed_ms, int(row["last_processed_ms"])),
                 json.dumps(pending_action, sort_keys=True) if pending_action else None, str(peak), wallet_id))
            db.commit()

    def events(self, wallet_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM crypto_paper_events WHERE wallet_id=? ORDER BY event_ms, event_id",
                              (wallet_id,)).fetchall()
        return [{**dict(row), "payload": json.loads(row["payload_json"])} for row in rows]

    def record_onchain_snapshot(self, rows: list[dict[str, Any]], *, observed_ms: int) -> int:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE crypto_onchain_observations SET visible=0, missing_since_ms=? WHERE visible=1",
                       (observed_ms,))
            for row in rows:
                db.execute("""INSERT INTO crypto_onchain_observations
                    (instrument, symbol, first_seen_ms, last_seen_ms, missing_since_ms, visible,
                     last_signal, last_reason, latest_json)
                    VALUES (?, ?, ?, ?, NULL, 1, ?, ?, ?)
                    ON CONFLICT(instrument) DO UPDATE SET
                      symbol=excluded.symbol, last_seen_ms=excluded.last_seen_ms,
                      missing_since_ms=NULL, visible=1, last_signal=excluded.last_signal,
                      last_reason=excluded.last_reason, latest_json=excluded.latest_json""",
                    (row["instrument"], row["symbol"], observed_ms, observed_ms,
                     row["signal"], row["reason"], json.dumps(row, sort_keys=True, default=str)))
            db.commit()
        return len(rows)

    def onchain_observations(self) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("""SELECT instrument, symbol, first_seen_ms, last_seen_ms, missing_since_ms,
                visible, last_signal, last_reason, latest_json FROM crypto_onchain_observations
                ORDER BY last_seen_ms DESC, instrument""").fetchall()
        return [{**dict(row), "latest": json.loads(row["latest_json"])} for row in rows]

    def acquire_worker_lease(self, *, owner_id: str, now_ms: int, expires_ms: int) -> bool:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute("""INSERT INTO crypto_paper_worker_lease (singleton, owner_id, expires_ms)
                VALUES (1, ?, ?)
                ON CONFLICT(singleton) DO UPDATE SET owner_id=excluded.owner_id, expires_ms=excluded.expires_ms
                WHERE crypto_paper_worker_lease.expires_ms <= ? OR crypto_paper_worker_lease.owner_id = ?""",
                (owner_id, expires_ms, now_ms, owner_id))
            db.commit()
            return cursor.rowcount == 1

    def renew_worker_lease(self, *, owner_id: str, now_ms: int, expires_ms: int) -> bool:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute("""UPDATE crypto_paper_worker_lease SET expires_ms=?
                WHERE singleton=1 AND owner_id=? AND expires_ms > ?""", (expires_ms, owner_id, now_ms))
            db.commit()
            return cursor.rowcount == 1

    def release_worker_lease(self, *, owner_id: str) -> bool:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute("DELETE FROM crypto_paper_worker_lease WHERE singleton=1 AND owner_id=?",
                                (owner_id,))
            db.commit()
            return cursor.rowcount == 1

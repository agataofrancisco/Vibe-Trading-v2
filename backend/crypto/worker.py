"""Opt-in local paper polling worker. Never submits exchange orders."""
from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from threading import Event, Lock, Thread
from typing import Any

from backend.crypto.paper import CryptoPaperEngine
from backend.crypto.providers import (
    SPOT_SYMBOLS,
    ProviderError,
    binance_book_ticker,
    binance_candles,
    binance_symbol_rules,
)
from backend.crypto.risk import SymbolRules
from backend.core.clock import resolve_clock, utc_timestamp


class CryptoPaperWorker:
    def __init__(self, engine: CryptoPaperEngine, *, poll_interval_seconds: float = 60.0,
                 kill_switch: Callable[[], bool] | None = None,
                 experiment_id: str = "momentum-v1") -> None:
        self.engine = engine
        self.poll_interval_seconds = max(10.0, float(poll_interval_seconds))
        self.kill_switch = kill_switch or (lambda: False)
        self.experiment_id = experiment_id
        self._lock = Lock()
        self._stop = Event()
        self._thread: Thread | None = None
        self._cooldown_until: dict[str, float] = {}
        self._lease_owner_id = uuid.uuid4().hex
        self._lease_duration_ms = int(max(60.0, self.poll_interval_seconds * 2) * 1000)
        self._state: dict[str, Any] = {"running": False, "last_poll_ms": None, "last_error": None,
                                       "poll_count": 0, "last_actions": []}

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {**self._state, "running": bool(self._thread and self._thread.is_alive()),
                    "mode": "PAPER", "execution_enabled": False}

    def start(self) -> dict[str, Any]:
        with self._lock:
            if not (self._thread and self._thread.is_alive()):
                self._stop.clear()
                self._thread = Thread(target=self._run, name="crypto-paper-worker", daemon=True)
                self._thread.start()
        return self.status()

    def stop(self, *, timeout_seconds: float = 10.0) -> dict[str, Any]:
        with self._lock:
            thread = self._thread
            self._stop.set()
        if thread:
            thread.join(timeout=max(0.0, timeout_seconds))
        return self.status()

    def _run(self) -> None:
        now_ms = int(utc_timestamp(resolve_clock(None).now()) * 1000)
        if not self.engine.store.acquire_worker_lease(owner_id=self._lease_owner_id, now_ms=now_ms,
                                                      expires_ms=now_ms + self._lease_duration_ms):
            with self._lock:
                self._state["last_error"] = "crypto_worker_already_running"
            return
        try:
            while not self._stop.is_set():
                now_ms = int(utc_timestamp(resolve_clock(None).now()) * 1000)
                renewed = self.engine.store.renew_worker_lease(
                    owner_id=self._lease_owner_id, now_ms=now_ms,
                    expires_ms=now_ms + self._lease_duration_ms,
                )
                if not renewed:
                    with self._lock:
                        self._state["last_error"] = "crypto_worker_lease_lost"
                    break
                try:
                    result = self.run_once()
                    with self._lock:
                        self._state.update(last_poll_ms=int(utc_timestamp(resolve_clock(None).now()) * 1000),
                                           last_error="; ".join(result["errors"]) or None,
                                           poll_count=self._state["poll_count"] + 1,
                                           last_actions=result["actions"])
                except Exception as exc:  # noqa: BLE001 - record safe error; worker remains stoppable.
                    with self._lock:
                        self._state.update(last_poll_ms=int(utc_timestamp(resolve_clock(None).now()) * 1000),
                                           last_error=str(exc)[:200],
                                           poll_count=self._state["poll_count"] + 1, last_actions=[])
                self._stop.wait(self.poll_interval_seconds)
        finally:
            self.engine.store.release_worker_lease(owner_id=self._lease_owner_id)
            with self._lock:
                self._state["running"] = False

    def run_once(self) -> dict[str, list[dict[str, Any]]]:
        results = []
        errors = []
        for symbol in SPOT_SYMBOLS:
            now = time.monotonic()
            if now < self._cooldown_until.get(symbol, 0.0):
                continue
            wallet_ids = [f"crypto:spot:{symbol}:{self.experiment_id}:{amount}" for amount in (1, 5, 10)]
            active = []
            for wallet_id in wallet_ids:
                try:
                    self.engine.store.wallet(wallet_id)
                    active.append(wallet_id)
                except KeyError:
                    continue
            if not active:
                continue
            try:
                bars = binance_candles(symbol)
                if not bars:
                    raise ProviderError("binance_no_closed_candles")
                rules = SymbolRules(**binance_symbol_rules(symbol))
                quote = binance_book_ticker(symbol)
            except ProviderError as exc:
                errors.append({"symbol": symbol, "reason": str(exc)})
                delay = max(self.poll_interval_seconds, exc.retry_after_seconds)
                self._cooldown_until[symbol] = time.monotonic() + delay
                continue
            self._cooldown_until.pop(symbol, None)
            quote_ms = int(quote["fetched_ms"])
            for wallet_id in active:
                actions = []
                executed = self.engine.execute_pending_at_quote(
                    wallet_id, bid=quote["bid"], ask=quote["ask"], bid_qty=quote["bid_qty"],
                    ask_qty=quote["ask_qty"], quote_ms=quote_ms, rules=rules,
                    kill_switch=self.kill_switch(),
                )
                if executed:
                    actions.append(executed)
                actions.extend(self.engine.process_closed_bars(
                    wallet_id, bars, rules=rules, kill_switch=self.kill_switch(), fill_next_open=False,
                    prime_history=True,
                ))
                results.append({"wallet_id": wallet_id, "actions": actions})
        return {"actions": results, "errors": errors}

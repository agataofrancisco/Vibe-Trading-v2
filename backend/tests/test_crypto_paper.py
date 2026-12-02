from decimal import Decimal
from threading import Event

from backend.crypto.paper import CryptoPaperEngine
from backend.crypto.risk import CryptoRiskManager, SymbolRules
from backend.crypto.storage import CryptoPaperStore
from backend.crypto.worker import CryptoPaperWorker

RULES = SymbolRules(min_qty=Decimal("0.001"), step_size=Decimal("0.001"), min_notional=Decimal("5"))


def history(count: int) -> list[dict]:
    rows = []
    for index in range(count):
        price = Decimal(100 + index)
        opened = index * 3_600_000
        rows.append({"open_ms": opened, "available_ms": opened + 3_600_000,
                     "open": price, "high": price, "low": price, "close": price,
                     "volume": Decimal(100)})
    return rows


def test_risk_sizing_checks_virtual_wallets_and_exchange_notional():
    risk = CryptoRiskManager()
    results = {
        amount: risk.check_entry(cash=Decimal(amount), equity=Decimal(amount), peak_equity=Decimal(amount),
                                 price=Decimal(100), rules=RULES, has_position=False)
        for amount in (1, 5, 10)
    }
    assert results[1].reason == "crypto_below_min_notional"
    assert results[5].reason == "crypto_below_min_notional"
    assert results[10].accepted
    assert results[10].notional >= RULES.min_notional
    assert results[10].cash_required <= Decimal(10)


def test_risk_fails_closed_for_unknown_rules_and_security():
    risk = CryptoRiskManager()
    args = dict(cash=Decimal(10), equity=Decimal(10), peak_equity=Decimal(10),
                price=Decimal(100), rules=None, has_position=False)
    assert risk.check_entry(**args).reason == "crypto_symbol_rules_unknown"
    assert risk.check_entry(**{**args, "rules": RULES}, security_verified=False).reason == "crypto_security_unverified"
    assert risk.check_entry(**{**args, "rules": RULES}, kill_switch=True).reason == "crypto_kill_switch"


def test_paper_replay_persists_fills_and_deduplicates_after_restart(tmp_path):
    db_path = tmp_path / "crypto-paper.db"
    first_engine = CryptoPaperEngine(CryptoPaperStore(db_path))
    wallet = first_engine.create_spot_wallet(symbol="BTCUSDT", initial_cash=Decimal(10), created_ms=0)
    bars = history(40)
    actions = first_engine.process_closed_bars(wallet["wallet_id"], bars, rules=RULES)
    assert any(action["status"] == "filled" for action in actions)
    before_restart = first_engine.snapshot(wallet["wallet_id"], mark_price=bars[-1]["close"])
    assert before_restart["position"] is not None
    assert before_restart["equity"] is not None
    assert Decimal(before_restart["fees_paid"]) > 0
    assert Decimal(before_restart["slippage_paid"]) > 0
    assert before_restart["journal"]
    assert first_engine.snapshot(wallet["wallet_id"])["equity"] is None

    resumed = CryptoPaperEngine(CryptoPaperStore(db_path))
    assert resumed.process_closed_bars(wallet["wallet_id"], bars, rules=RULES) == []
    after_duplicate = resumed.snapshot(wallet["wallet_id"], mark_price=bars[-1]["close"])
    assert after_duplicate["position"] == before_restart["position"]
    assert len(resumed.store.events(wallet["wallet_id"])) == len(first_engine.store.events(wallet["wallet_id"]))

    extended = history(70)
    exit_actions = resumed.process_closed_bars(wallet["wallet_id"], extended, rules=RULES)
    assert any(action["action"] == "exit" for action in exit_actions)
    assert resumed.snapshot(wallet["wallet_id"], mark_price=extended[-1]["close"])["position"] is None


def test_paper_recovers_pending_entry_after_restart_without_duplicate_fill(tmp_path):
    db_path = tmp_path / "pending-recovery.db"
    first = CryptoPaperEngine(CryptoPaperStore(db_path))
    wallet = first.create_spot_wallet(symbol="BTCUSDT", initial_cash=Decimal(10), created_ms=0)
    bars = history(40)
    first.process_closed_bars(wallet["wallet_id"], bars[:20], rules=RULES)
    checkpoint = first.store.wallet(wallet["wallet_id"])
    assert checkpoint["pending_action"]["action"] == "enter_long"
    assert checkpoint["position"] is None

    recovered = CryptoPaperEngine(CryptoPaperStore(db_path))
    actions = recovered.process_closed_bars(wallet["wallet_id"], bars, rules=RULES)
    assert sum(action["action"] == "entry" and action["status"] == "filled" for action in actions) == 1
    recovered.process_closed_bars(wallet["wallet_id"], bars, rules=RULES)
    entry_events = [event for event in recovered.store.events(wallet["wallet_id"])
                    if event["kind"] == "entry" and event["status"] == "filled"]
    assert len(entry_events) == 1


def test_paper_engine_rejects_gapped_bar_feed(tmp_path):
    engine = CryptoPaperEngine(CryptoPaperStore(tmp_path / "paper.db"))
    wallet = engine.create_spot_wallet(symbol="BTCUSDT", initial_cash=Decimal(10), created_ms=0)
    bars = history(25)
    bars[-1]["open_ms"] += 3_600_000
    try:
        engine.process_closed_bars(wallet["wallet_id"], bars, rules=RULES)
    except ValueError as exc:
        assert "gap" in str(exc)
    else:
        raise AssertionError("gapped paper feed must be rejected")


def test_live_paper_path_uses_current_bid_ask_not_past_candle_open(tmp_path):
    engine = CryptoPaperEngine(CryptoPaperStore(tmp_path / "paper.db"))
    wallet = engine.create_spot_wallet(symbol="BTCUSDT", initial_cash=Decimal(10), created_ms=0)
    bars = history(30)
    engine.process_closed_bars(wallet["wallet_id"], bars, rules=RULES, fill_next_open=False)
    pending = engine.store.wallet(wallet["wallet_id"])["pending_action"]
    assert pending is not None and pending["action"] == "enter_long"
    assert engine.store.position(wallet["wallet_id"]) is None

    fill = engine.execute_pending_at_quote(
        wallet["wallet_id"], bid=Decimal(129), ask=Decimal(130), bid_qty=Decimal(1), ask_qty=Decimal(1),
        quote_ms=2_000_000_000_000, rules=RULES,
    )
    assert fill["status"] == "filled"
    position = engine.store.position(wallet["wallet_id"])
    assert position["entry_price"] > Decimal(130)
    assert engine.store.wallet(wallet["wallet_id"])["pending_action"] is None


def test_paper_cold_start_primes_history_and_only_schedules_latest_bar(tmp_path):
    engine = CryptoPaperEngine(CryptoPaperStore(tmp_path / "cold-start.db"))
    wallet = engine.create_spot_wallet(symbol="BTCUSDT", initial_cash=Decimal(10), created_ms=0)
    bars = history(32)
    for bar in bars[:-1]:
        bar.update({"open": Decimal(100), "high": Decimal(100), "low": Decimal(100), "close": Decimal(100)})
    bars[-1].update({"open": Decimal(100), "high": Decimal(120), "low": Decimal(100), "close": Decimal(120)})

    engine.process_closed_bars(wallet["wallet_id"], bars, rules=RULES,
                               fill_next_open=False, prime_history=True)
    state = engine.store.wallet(wallet["wallet_id"])
    assert state["last_processed_ms"] == bars[-1]["available_ms"]
    assert state["pending_action"]["action"] == "enter_long"
    assert state["pending_action"]["decision_ms"] == bars[-1]["available_ms"]
    signal_events = [event for event in engine.store.events(wallet["wallet_id"]) if event["kind"] == "signal"]
    assert len(signal_events) == 1


def test_onchain_observations_mark_disappearing_tokens(tmp_path):
    store = CryptoPaperStore(tmp_path / "paper.db")
    row = {"instrument": "sol:" + "A" * 32, "symbol": "MEME", "signal": "observe", "reason": "unsafe"}
    assert store.record_onchain_snapshot([row], observed_ms=1000) == 1
    assert store.onchain_observations()[0]["visible"] == 1
    store.record_onchain_snapshot([], observed_ms=2000)
    observed = store.onchain_observations()[0]
    assert observed["visible"] == 0
    assert observed["missing_since_ms"] == 2000


def test_worker_honors_provider_retry_after_per_symbol(tmp_path, monkeypatch):
    import backend.crypto.worker as worker_module

    engine = CryptoPaperEngine(CryptoPaperStore(tmp_path / "paper.db"))
    engine.create_spot_wallet(symbol="BTCUSDT", initial_cash=Decimal(10), created_ms=0)
    worker = CryptoPaperWorker(engine, poll_interval_seconds=10)
    calls = []

    def rate_limited(symbol):
        calls.append(symbol)
        raise worker_module.ProviderError("binance_rate_limited", retry_after_seconds=90)

    monkeypatch.setattr(worker_module, "binance_candles", rate_limited)
    first = worker.run_once()
    assert first["errors"] == [{"symbol": "BTCUSDT", "reason": "binance_rate_limited"}]
    assert calls == ["BTCUSDT"]

    second = worker.run_once()
    assert second["errors"] == []
    assert calls == ["BTCUSDT"]

    worker._cooldown_until["BTCUSDT"] = 0
    worker.run_once()
    assert calls == ["BTCUSDT", "BTCUSDT"]


def test_worker_lease_prevents_competing_processes_and_recovers_after_expiry(tmp_path):
    store_a = CryptoPaperStore(tmp_path / "paper.db")
    store_b = CryptoPaperStore(tmp_path / "paper.db")
    assert store_a.acquire_worker_lease(owner_id="worker-a", now_ms=1000, expires_ms=2000)
    assert not store_b.acquire_worker_lease(owner_id="worker-b", now_ms=1500, expires_ms=2500)
    assert store_b.acquire_worker_lease(owner_id="worker-b", now_ms=2000, expires_ms=3000)
    assert not store_a.renew_worker_lease(owner_id="worker-a", now_ms=2100, expires_ms=3100)
    assert not store_a.release_worker_lease(owner_id="worker-a")
    assert store_b.renew_worker_lease(owner_id="worker-b", now_ms=2200, expires_ms=3200)
    assert store_b.release_worker_lease(owner_id="worker-b")


def test_worker_stop_releases_lease_for_restart(tmp_path):
    engine = CryptoPaperEngine(CryptoPaperStore(tmp_path / "paper.db"))
    first = CryptoPaperWorker(engine, poll_interval_seconds=10)
    first_poll = Event()
    first.run_once = lambda: (first_poll.set() or {"actions": [], "errors": []})
    first.start()
    assert first_poll.wait(2)
    assert first.stop(timeout_seconds=2)["running"] is False

    second = CryptoPaperWorker(engine, poll_interval_seconds=10)
    second_poll = Event()
    second.run_once = lambda: (second_poll.set() or {"actions": [], "errors": []})
    second.start()
    assert second_poll.wait(2)
    assert second.stop(timeout_seconds=2)["running"] is False

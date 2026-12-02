from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException

from backend.crypto import api, providers
from backend.crypto.backtest import _simulate, run_spot_backtest
from backend.crypto.onchain import evaluate_onchain_candidate
from backend.crypto.paper import CryptoPaperEngine
from backend.crypto.risk import SymbolRules
from backend.crypto.storage import CryptoPaperStore
from backend.crypto.strategies import momentum_snapshot
from backend.research.trial_ledger import TrialLedger


def candle(index: int, price: int) -> list:
    start = index * 3_600_000
    return [start, str(price), str(price + 1), str(price - 1),
            str(price), "100", start + 3_599_999]


def test_binance_excludes_unclosed_and_future_candles():
    raw = [candle(i, i + 2) for i in range(25)]
    bars = providers.parse_closed_klines(raw, 20 * 3_600_000)
    assert len(bars) == 20
    assert bars[-1]["close"] == Decimal(21)
    assert momentum_snapshot(bars, 20 * 3_600_000)["signal"] == "long_candidate"


def test_gap_is_not_silently_filled():
    with pytest.raises(providers.ProviderError, match="gap"):
        providers.parse_closed_klines([candle(0, 2), candle(2, 4)], 4 * 3_600_000)


def test_binance_parser_accepts_five_minute_candles_with_exact_continuity():
    interval_ms = 300_000
    raw = []
    for index in range(3):
        opened = index * interval_ms
        raw.append([opened, "100", "101", "99", "100", "1", opened + interval_ms - 1])

    bars = providers.parse_closed_klines(raw, 3 * interval_ms, interval_ms=interval_ms)

    assert len(bars) == 3
    assert bars[1]["open_ms"] == interval_ms


def test_binance_retry_after_is_bounded_and_parsed():
    response = providers.httpx.Response(429, headers={"Retry-After": "120"})
    assert providers._provider_retry_after(response) == 120
    too_long = providers.httpx.Response(418, headers={"Retry-After": "999999"})
    assert providers._provider_retry_after(too_long) == 86_400
    malformed = providers.httpx.Response(429, headers={"Retry-After": "unknown"})
    assert providers._provider_retry_after(malformed) is None


def test_non_finite_price_is_rejected():
    raw = candle(0, 2)
    raw[4] = "NaN"
    with pytest.raises(providers.ProviderError, match="invalid_ohlcv"):
        providers.parse_closed_klines([raw], 3_600_000)


def test_future_bars_do_not_change_signal():
    raw = [candle(i, i + 2) for i in range(22)]
    now = 20 * 3_600_000
    all_bars = providers.parse_closed_klines(raw, 22 * 3_600_000)
    assert momentum_snapshot(all_bars, now) == momentum_snapshot(all_bars[:20], now)


def test_stale_candle_is_observe():
    raw = [candle(i, i + 2) for i in range(20)]
    bars = providers.parse_closed_klines(raw, 20 * 3_600_000)
    assert momentum_snapshot(bars, 22 * 3_600_000)["reason"] == "stale_candle"


def test_gmgn_same_ticker_distinct_mints_and_no_execution():
    rows = providers.parse_gmgn_trending({"code": 0, "data": {"rank": [
        {"chain": "sol", "address": "A" * 32, "symbol": "MEME", "price": "1", "liquidity": "100"},
        {"chain": "sol", "address": "B" * 32, "symbol": "MEME", "price": "2", "liquidity": "200"},
    ]}})
    assert len(rows) == 2
    assert rows[0]["instrument"] != rows[1]["instrument"]
    assert all(row["signal"] == "observe" for row in rows)


def test_gmgn_malformed_envelope():
    with pytest.raises(providers.ProviderError):
        providers.parse_gmgn_trending({"code": 0, "data": {}})


def test_onchain_discovery_requires_explicit_security_and_liquidity():
    now_ms = 2_000_000_000_000
    payload = {"code": 0, "data": {"rank": [{
        "chain": "sol", "address": "A" * 32, "symbol": "MEME", "price": "1",
        "liquidity": "80000", "creation_timestamp": str((now_ms - 3_600_000) // 1000),
        "price_change_percent1h": "8", "is_wash_trading": False,
        "renounced_mint": True, "renounced_freeze_account": True, "burn_status": "burn",
        "top_10_holder_rate": "0.12", "rug_ratio": "0.02", "buy_tax": "", "sell_tax": "",
        "bundler_rate": "0.1",
    }]}}
    row = providers.parse_gmgn_trending(payload)[0]
    candidate = evaluate_onchain_candidate(row, now_ms=now_ms)
    assert candidate["signal"] == "long_candidate"
    assert candidate["setup_id"] == "solana-discovery-v1:sol:" + "A" * 32
    incomplete = evaluate_onchain_candidate({"chain": "sol", "instrument": "sol:" + "B" * 32}, now_ms=now_ms)
    assert incomplete["signal"] == "observe"
    assert incomplete["reason"] == "token_age_unknown"


def test_gmgn_missing_key_does_not_run_cli(monkeypatch):
    monkeypatch.delenv("GMGN_API_KEY", raising=False)
    with pytest.raises(providers.ProviderError, match="api_key_missing"):
        providers.gmgn_trending()


def test_gmgn_rejects_unpinned_cli_and_uses_isolated_config(monkeypatch):
    monkeypatch.setenv("GMGN_API_KEY", "published-smoke-test-key")
    monkeypatch.setenv("GMGN_PRIVATE_KEY", "must-not-be-inherited")
    monkeypatch.setattr(providers.shutil, "which", lambda _: "gmgn-cli")
    captured = {}

    def version_probe(command, *, env, **kwargs):
        captured.update(env)
        return providers.subprocess.CompletedProcess(command, 0, b"9.9.9")

    monkeypatch.setattr(providers.subprocess, "run", version_probe)
    monkeypatch.setattr(providers.subprocess, "Popen", lambda *args, **kwargs: pytest.fail("unsupported CLI must stop"))
    with pytest.raises(providers.ProviderError, match="version_unsupported"):
        providers.gmgn_trending()
    assert "GMGN_PRIVATE_KEY" not in captured
    assert "tradeagent-gmgn-readonly-" in captured["HOME"]


def test_cache_throttles_failure():
    cache = providers.ScanCache()
    calls = []

    def fail():
        calls.append(1)
        raise providers.ProviderError("rate_limited")

    assert cache.get(fail)[1] == "rate_limited"
    assert cache.get(fail)[1] == "rate_limited"
    assert len(calls) == 1


def test_cache_health_tracks_provider_errors_staleness_and_recovery():
    cache = providers.ScanCache(ttl=60)
    assert cache.health()["state"] == "unknown"
    cache.get(lambda: [{"instrument": "binance:BTCUSDT", "reason": "momentum_v1_research_only"}])
    assert cache.health()["state"] == "healthy"
    old_success_ms = cache.last_success_ms
    assert old_success_ms is not None
    assert cache.health(now_ms=old_success_ms + 61_000)["state"] == "stale"

    cache.expires = 0
    cache.get(lambda: [{"instrument": "binance:BTCUSDT", "reason": "binance_unavailable"}])
    degraded = cache.health()
    assert degraded["state"] == "degraded"
    assert degraded["row_errors"] == [{"instrument": "binance:BTCUSDT", "reason": "binance_unavailable"}]
    assert degraded["consecutive_failures"] == 0

    cache.expires = 0
    cache.get(lambda: (_ for _ in ()).throw(providers.ProviderError("gmgn_unavailable", retry_after_seconds=120)))
    assert cache.health()["state"] == "degraded"
    assert cache.health()["consecutive_failures"] == 1
    assert cache.health()["retry_after_seconds"] > 0

    cache.expires = 0
    cache.get(lambda: [{"instrument": "binance:BTCUSDT", "reason": "momentum_v1_research_only"}])
    assert cache.health()["state"] == "healthy"
    assert cache.health()["consecutive_failures"] == 0


def test_provider_health_endpoint_reports_cache_state(monkeypatch):
    spot = providers.ScanCache()
    gmgn = providers.ScanCache()
    spot.get(lambda: [{"instrument": "binance:BTCUSDT", "reason": "momentum_v1_research_only"}])
    gmgn.get(lambda: (_ for _ in ()).throw(providers.ProviderError("gmgn_unavailable")))
    monkeypatch.setattr(api, "spot_cache", spot)
    monkeypatch.setattr(api, "gmgn_cache", gmgn)
    response = api.provider_health()
    assert response["providers"]["binance_spot"]["state"] == "healthy"
    assert response["providers"]["gmgn_solana"]["state"] == "degraded"
    assert response["execution_enabled"] is False


def _history(count: int, *, rising: bool = True) -> list[dict]:
    bars = []
    for index in range(count):
        price = Decimal(100 + index if rising else 100)
        start = index * 3_600_000
        bars.append({"open_ms": start, "available_ms": start + 3_600_000,
                     "open": price, "high": price, "low": price, "close": price,
                     "volume": Decimal(100)})
    return bars


def _paper_decision_trace(engine: CryptoPaperEngine, wallet_id: str) -> list[dict]:
    return [
        {"available_ms": event["event_ms"], "action": event["payload"]["action"],
         "reason": event["payload"]["reason"]}
        for event in engine.store.events(wallet_id) if event["kind"] == "signal"
    ]


def _assert_paper_replay_parity(bars: list[dict], tmp_path) -> list[dict]:
    replay = _simulate(bars, segment_start=0, segment_end=len(bars), symbol="BTCUSDT")
    engine = CryptoPaperEngine(CryptoPaperStore(tmp_path / "parity.sqlite"))
    wallet = engine.create_spot_wallet(symbol="BTCUSDT", initial_cash=Decimal(10), created_ms=0)
    rules = SymbolRules(min_qty=Decimal("0.001"), step_size=Decimal("0.001"), min_notional=Decimal(5))
    engine.process_closed_bars(wallet["wallet_id"], bars, rules=rules)
    assert replay["decision_trace"] == _paper_decision_trace(engine, wallet["wallet_id"])
    return replay["decision_trace"]


def test_spot_backtest_is_chronological_and_compares_baselines():
    result = run_spot_backtest(_history(300), symbol="BTCUSDT", data_hash="fixture")
    assert result["split"] == {"design": "60%", "validation": "20%", "holdout": "20%"}
    assert result["playbook"] == "spot_momentum_v1"
    assert result["windows"]["holdout"]["strategy"]["trades"] == 0
    assert result["windows"]["holdout"]["strategy"]["open_position"] is False
    assert result["onchain"]["status"] == "NOT_RUN"
    assert result["research_only"] is True


def test_paper_and_replay_share_identical_v1_decision_trace(tmp_path):
    trace = _assert_paper_replay_parity(_history(50), tmp_path)
    assert any(row["reason"] == "time_expiry" for row in trace)


def test_paper_and_replay_match_flat_market_without_entries(tmp_path):
    trace = _assert_paper_replay_parity(_history(40, rising=False), tmp_path)
    assert all(row["action"] != "enter_long" for row in trace)


def test_paper_and_replay_match_close_confirmed_stop(tmp_path):
    bars = _history(40)
    crash = bars[30]
    crash.update({"open": Decimal(130), "high": Decimal(130), "low": Decimal(80), "close": Decimal(80)})
    trace = _assert_paper_replay_parity(bars, tmp_path)
    assert any(row["reason"] == "stop_loss_close" for row in trace)


def test_wallet_capital_scenarios_apply_symbol_minimum_notional():
    rules = SymbolRules(min_qty=Decimal("0.001"), step_size=Decimal("0.001"), min_notional=Decimal(5))
    report = run_spot_backtest(_history(300), symbol="BTCUSDT", data_hash="fixture", rules=rules)
    scenarios = report["windows"]["design"]["wallet_scenarios"]
    assert scenarios["1"]["strategy"]["trades"] == 0
    assert scenarios["5"]["strategy"]["trades"] == 0
    assert scenarios["10"]["strategy"]["trades"] == 1
    assert scenarios["1"]["strategy"]["rejections"][0]["reason"] == "crypto_below_min_notional"
    assert scenarios["1"]["buy_and_hold"]["rejection_reason"] == "crypto_below_min_notional"


def test_holdout_prices_cannot_change_earlier_backtest_windows():
    original = _history(300)
    changed_future = _history(300)
    for bar in changed_future[240:]:
        bar["open"] *= 4
        bar["high"] *= 4
        bar["low"] *= 4
        bar["close"] *= 4
    first = run_spot_backtest(original, symbol="BTCUSDT", data_hash="same")
    second = run_spot_backtest(changed_future, symbol="BTCUSDT", data_hash="same")
    assert first["windows"]["design"] == second["windows"]["design"]
    assert first["windows"]["validation"] == second["windows"]["validation"]


def test_spot_backtest_requires_enough_ordered_history():
    with pytest.raises(ValueError, match="200"):
        run_spot_backtest(_history(199), symbol="BTCUSDT", data_hash="fixture")
    bars = _history(200)
    bars[20]["open_ms"] = bars[19]["open_ms"]
    with pytest.raises(ValueError, match="chronological"):
        run_spot_backtest(bars, symbol="BTCUSDT", data_hash="fixture")
    bars = _history(200)
    for bar in bars[20:]:
        bar["open_ms"] += 3_600_000
    with pytest.raises(ValueError, match="gap"):
        run_spot_backtest(bars, symbol="BTCUSDT", data_hash="fixture")


def test_api_spot_backtest_records_trials_and_guards_holdout(monkeypatch, tmp_path):
    bars = _history(300)
    monkeypatch.setattr(api, "binance_historical_candles", lambda *args: (bars, "sha256-fixture"))
    monkeypatch.setattr(api, "binance_symbol_rules", lambda _: {
        "min_qty": Decimal("0.001"), "step_size": Decimal("0.001"), "min_notional": Decimal("5")
    })
    monkeypatch.setattr(api, "crypto_ledger", TrialLedger(tmp_path))
    monkeypatch.setattr(api, "enabled", lambda: True)
    monkeypatch.setattr(api, "backtest_enabled", lambda: True)
    result = api.spot_backtest("BTCUSDT", date(2025, 1, 1), date(2025, 2, 1))
    assert set(result["trial_ids"]) == {"design", "validation", "holdout"}
    assert len(api.crypto_ledger.trials()) == 3
    with pytest.raises(HTTPException) as error:
        api.spot_backtest("BTCUSDT", date(2025, 1, 1), date(2025, 2, 1))
    assert error.value.status_code == 409

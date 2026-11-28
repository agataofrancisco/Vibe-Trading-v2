from decimal import Decimal

import pytest

from backend.crypto import providers
from backend.crypto.strategies import momentum_snapshot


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


def test_gmgn_missing_key_does_not_run_cli(monkeypatch):
    monkeypatch.delenv("GMGN_API_KEY", raising=False)
    with pytest.raises(providers.ProviderError, match="api_key_missing"):
        providers.gmgn_trending()


def test_cache_throttles_failure():
    cache = providers.ScanCache()
    calls = []

    def fail():
        calls.append(1)
        raise providers.ProviderError("rate_limited")

    assert cache.get(fail)[1] == "rate_limited"
    assert cache.get(fail)[1] == "rate_limited"
    assert len(calls) == 1

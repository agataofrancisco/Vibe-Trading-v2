from __future__ import annotations

import os

import pandas as pd

# `backend.ctrader_client` reads its account id at import time.
os.environ.setdefault("CTRADER_ACCOUNT_ID", "1")
os.environ.setdefault("CTRADER_HOST_TYPE", "demo")

from backend.adapters import ctrader as ctrader_adapter  # noqa: E402


def _daily_rows(days: int = 30) -> list[dict]:
    dates = pd.date_range("2026-01-01", periods=days, freq="D", tz="UTC")
    rows = []
    for index, timestamp in enumerate(dates):
        open_price = 2400.0 + index
        rows.append(
            {
                "time": timestamp.isoformat(),
                "open": open_price,
                "high": open_price + 6.0,
                "low": open_price - 6.0,
                "close": open_price + 2.0,
                "volume": 100 + index,
            }
        )
    return rows


def _ready_transport(monkeypatch, symbol: str = "XAUUSD") -> None:
    monkeypatch.setattr(ctrader_adapter.ctd, "is_connected", lambda: True)
    monkeypatch.setattr(ctrader_adapter.ctd, "is_authorized", lambda: True)
    monkeypatch.setattr(ctrader_adapter.ctd, "symbol_name_to_id", {symbol: 41})


def test_w1_falls_back_to_d1_aggregation(monkeypatch) -> None:
    _ready_transport(monkeypatch)
    calls: list[str] = []

    def fake_get_ohlc_data(symbol: str, tf: str, n: int):
        calls.append(tf)
        if tf == "W1":
            raise RuntimeError("W1 not supported by broker")
        assert tf == "D1"
        return _daily_rows()

    monkeypatch.setattr(ctrader_adapter.ctd, "get_ohlc_data", fake_get_ohlc_data)

    frame, price = ctrader_adapter.adapter.get_bars("XAUUSD", "W1", 4)

    assert calls == ["W1", "D1"]
    assert frame.attrs["bar_source"] == "aggregated_d1"
    assert len(frame) <= 4
    assert frame["high"].max() >= frame["low"].min()
    assert price == float(frame["close"].iloc[-1])


def test_w1_uses_broker_data_when_available(monkeypatch) -> None:
    _ready_transport(monkeypatch)

    def fake_get_ohlc_data(symbol: str, tf: str, n: int):
        assert tf == "W1"
        return _daily_rows(10)

    monkeypatch.setattr(ctrader_adapter.ctd, "get_ohlc_data", fake_get_ohlc_data)

    frame, _price = ctrader_adapter.adapter.get_bars("XAUUSD", "W1", 5)

    assert frame.attrs["bar_source"] == "broker"
    assert len(frame) <= 5


def test_w1_still_rejects_unknown_timeframes(monkeypatch) -> None:
    _ready_transport(monkeypatch)

    try:
        ctrader_adapter.adapter.get_bars("XAUUSD", "M2", 5)
    except ValueError as exc:
        assert "Invalid timeframe" in str(exc)
    else:
        raise AssertionError("Expected ValueError for unsupported timeframe")

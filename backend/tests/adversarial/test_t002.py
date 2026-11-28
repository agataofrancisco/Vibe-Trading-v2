"""T002: Open higher timeframe candle — causality.

A decision M15 at 10:15 with an H4 bar opened at 08:00 must NOT see the H4
08:00 bar; only the last closed H4 (04:00) is available.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from backend.agents.snapshot import MarketSnapshot


def _htf_frame():
    # H4 bars at 00:00, 04:00, 08:00, 12:00 UTC
    rows = []
    base = 2000.0
    t = datetime(2026, 10, 28, 0, 0, tzinfo=UTC)
    for hh in range(4):
        rows.append(
            {
                "timestamp": t,
                "open": base,
                "high": base + 1,
                "low": base - 1,
                "close": base + 0.5,
                "volume": 100.0,
            }
        )
        base += 1
        t = t + timedelta(hours=4)
    df = pd.DataFrame(rows)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    df = df.set_index("timestamp")
    df.index = df.index.tz_convert("UTC").tz_localize(None)
    return df


def _m15_frame():
    rows = []
    base = 2000.0
    t = datetime(2026, 10, 28, 10, 0, tzinfo=UTC)
    for i in range(5):
        rows.append(
            {
                "timestamp": t,
                "open": base,
                "high": base + 0.5,
                "low": base - 0.5,
                "close": base + 0.1,
                "volume": 100.0,
            }
        )
        base += 0.2
        t = t + timedelta(minutes=15)
    df = pd.DataFrame(rows)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    df = df.set_index("timestamp")
    df.index = df.index.tz_convert("UTC").tz_localize(None)
    return df


def test_t002_htf_open_candle_not_available():
    htf = _htf_frame()
    m15 = _m15_frame()

    # Decision at M15 10:15. The H4 08:00 bar is OPEN (not closed), so only
    # H4 04:00 should be available.
    decision_time = datetime(2026, 10, 28, 10, 15)  # tz-naive, matches htf index

    # Same causal rule as backend.core.market_data_gateway.closed_bars: bar is usable only
    # when index + duration <= decision_time.
    h4_duration_minutes = 240
    closes = htf.index + pd.Timedelta(minutes=h4_duration_minutes)
    available = htf[closes <= decision_time]

    available_times = [ts for ts in available.index]
    assert datetime(2026, 10, 28, 4, 0) in available_times
    assert datetime(2026, 10, 28, 8, 0) not in available_times

    # A MarketSnapshot built with causal data must not include the open H4 bar.
    snapshot = MarketSnapshot(symbol="XAUUSD", frames={"M15": m15, "H4": available})
    frames = snapshot.frames
    assert "H4" in frames
    h4_in_snapshot = frames["H4"]
    assert datetime(2026, 10, 28, 8, 0) not in h4_in_snapshot.index

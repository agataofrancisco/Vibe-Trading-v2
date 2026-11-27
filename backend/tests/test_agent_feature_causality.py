"""Tests for feature causal availability and truncation parity.

Covers: build_feature_snapshot propagating event_time/available_at,
truncation parity (features at time t match truncated calculation),
and that confirmed swing points are not available before confirmation bars.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from backend.agents.features import build_feature_snapshot, detect_bos_choch, market_structure, detect_liquidity_sweep
from backend.services.causal_snapshot import confirm_swing_point, compute_session


def _make_df(n: int = 60, start: str = "2026-01-05 09:00:00", tf_minutes: int = 15) -> pd.DataFrame:
    idx = pd.date_range(start=start, periods=n, freq=f"{tf_minutes}min", tz="UTC")
    close = 100.0 + (pd.Series(range(n)) * 0.1)
    return pd.DataFrame(
        {
            "open": (close - 0.05).values,
            "high": (close + 0.10).values,
            "low": (close - 0.10).values,
            "close": close.values,
            "volume": [1000.0] * n,
        },
        index=idx,
    )


def test_build_feature_snapshot_propagates_causal_fields():
    df = _make_df()
    event_time = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
    available_at = datetime(2026, 1, 5, 10, 15, tzinfo=UTC)
    feats = build_feature_snapshot(
        df,
        timeframe="M15",
        event_time=event_time,
        available_at=available_at,
        definition_version="1.0.0",
    )
    assert feats.event_time == event_time
    assert feats.available_at == available_at
    assert feats.definition_version == "1.0.0"


def test_truncation_parity_atr():
    """ATR computed on a truncated prefix must match the last value of ATR
    computed on the full series (no look-ahead)."""
    df = _make_df(n=50)
    full_atr = build_feature_snapshot(df, timeframe="M15").atr
    assert full_atr is not None

    # Truncate at bar 30: ATR at bar 30 should match full-series ATR at bar 30.
    truncated = df.iloc[:30]
    truncated_atr = build_feature_snapshot(truncated, timeframe="M15").atr
    assert truncated_atr is not None

    # Compute ATR at position 30 directly from full series using same window.
    # atr() uses rolling(period).mean() on true_range -> last value is at last bar.
    from backend.agents.features import atr_series

    full_series = atr_series(df, period=14)
    expected_at_r_30 = float(full_series.iloc[29])
    assert abs(truncated_atr - expected_at_r_30) < 1e-9


def test_truncation_parity_ema():
    """EMA on truncated prefix must match EMA at that bar in full series."""
    df = _make_df(n=50)
    full_ema = build_feature_snapshot(df, timeframe="M15").ema_fast
    assert full_ema is not None

    truncated = df.iloc[:30]
    truncated_ema = build_feature_snapshot(truncated, timeframe="M15").ema_fast
    assert truncated_ema is not None

    from backend.agents.features import ema

    full_series = ema(df["close"], 20)
    expected_ema_30 = float(full_series.iloc[29])
    assert abs(truncated_ema - expected_ema_30) < 1e-6


def test_swing_not_available_before_confirmation():
    """A swing point needs lookback bars on the right; it must not be
    reported before those confirmation bars exist."""
    df = _make_df(n=40)
    # Current position is at bar 20 (0-indexed). A swing at index 15 with
    # lookback=5 needs bars 10-20 confirmed, i.e. index+5=20 <= current_position=20.
    assert confirm_swing_point(df, index=15, lookback=5, current_position=20) is True
    # At current_position=19, the swing at index 15 is not yet confirmed.
    assert confirm_swing_point(df, index=15, lookback=5, current_position=19) is False


def test_session_of_handles_utc_naive():
    from backend.agents.features import session_of

    ts_naive = datetime(2026, 11, 26, 10, 0)  # naive UTC
    s = session_of(ts_naive)
    assert s == "london"  # 10:00 UTC -> London session

    ts_utc = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)  # 10:00 EST -> NY session
    s = session_of(ts_utc)
    assert s == "ny"


def test_feature_available_at_before_event_is_invalid_semantically():
    """available_at must be >= event_time for a causal feature. This test
    documents the invariant; build_feature_snapshot does not enforce it
    (callers must)."""
    event_time = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
    available_at = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)  # before event_time
    df = _make_df()
    feats = build_feature_snapshot(
        df, timeframe="M15", event_time=event_time, available_at=available_at
    )
    assert feats.event_time == event_time
    assert feats.available_at == available_at
    # The invariant is that callers must ensure available_at >= event_time;
    # this test records the values as passed through.


def test_compute_session_dst_transition():
    # Spring forward in Europe/London: 2026-03-29 01:00 UTC -> 02:00 BST (DST starts)
    ts = datetime(2026, 3, 29, 1, 0, tzinfo=UTC)
    s = compute_session(ts, timezone_name="Europe/London")
    assert s is not None
    assert s.is_dst is True
    assert s.local_hour == 2
    # Local hour 2 falls in the "asia" bucket (0-7) of the hour-based logic.
    assert s.label == "asia"

"""Tests for the causal snapshot contract (harden-market-data-and-time).

Covers: immutable snapshot publication, FeatureRef causal availability,
session computation with DST, data quality validation, swing confirmation,
and snapshot -> CausalSnapshot conversion.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from backend.services.causal_snapshot import (
    CausalSnapshot,
    DataQuality,
    FeatureRef,
    FrameRef,
    QuoteRef,
    SessionRef,
    compute_session,
    confirm_swing_point,
    validate_frame_quality,
    build_causal_snapshot,
)
from backend.agents.snapshot import MarketSnapshot


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------

def _make_df(n: int = 30, start: str = "2026-01-05 09:00:00", tf_minutes: int = 15) -> pd.DataFrame:
    """Build a clean OHLCV DataFrame with a DatetimeIndex."""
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


# ---------------------------------------------------------------------------
# FeatureRef / CausalSnapshot construction
# ---------------------------------------------------------------------------


def test_feature_ref_defaults():
    fr = FeatureRef(field_name="atr", value=1.5)
    assert fr.field_name == "atr"
    assert fr.value == 1.5
    assert fr.event_time is None
    assert fr.available_at is None
    assert fr.source_ids == ()
    assert fr.definition_version == "1.0.0"
    assert fr.validity == "available"


def test_causal_snapshot_is_frozen():
    snap = build_causal_snapshot(
        symbol="XAUUSD",
        as_of=datetime(2026, 11, 26, 10, 0, tzinfo=UTC),
        trigger_timeframe="M15",
        quote=QuoteRef(bid=2000.0, ask=2000.10, available_at=datetime(2026, 11, 26, 10, 0, tzinfo=UTC)),
        feature_refs={
            "atr": FeatureRef(field_name="atr", value=1.5, available_at=datetime(2026, 11, 26, 9, 55, tzinfo=UTC)),
        },
    )
    assert snap.snapshot_id is not None
    assert len(snap.snapshot_id) == 24
    assert snap.symbol == "XAUUSD"
    assert snap.trigger_timeframe == "M15"
    assert snap.quote.bid == 2000.0
    # Frozen: should not allow attribute assignment
    with pytest.raises(Exception):
        snap.symbol = "EURUSD"


def test_causal_snapshot_available_timeframes():
    snap = build_causal_snapshot(
        symbol="EURUSD",
        as_of=datetime(2026, 11, 26, 10, 0, tzinfo=UTC),
        trigger_timeframe="M15",
        frames={
            "M15": FrameRef(timeframe="M15", bars=_make_df(), status="closed"),
            "H1": FrameRef(timeframe="H1", bars=_make_df(), status="forming"),
        },
    )
    assert "M15" in snap.available_timeframes
    assert "H1" not in snap.available_timeframes  # forming, not closed


def test_causal_snapshot_is_usable():
    snap = build_causal_snapshot(
        symbol="EURUSD",
        as_of=datetime(2026, 11, 26, 10, 0, tzinfo=UTC),
        trigger_timeframe="M15",
        frames={
            "M5": FrameRef(timeframe="M5", bars=_make_df(), status="closed"),
            "M15": FrameRef(timeframe="M15", bars=_make_df(), status="closed"),
        },
    )
    assert snap.is_usable(("M5", "M15"))
    assert not snap.is_usable(("M5", "H1"))


# ---------------------------------------------------------------------------
# Session computation (DST)
# ---------------------------------------------------------------------------


def test_compute_session_london_winter():
    # 10:00 UTC = 10:00 GMT (winter, no DST) -> London session (7-12)
    ts = datetime(2026, 1, 15, 10, 0, tzinfo=UTC)
    s = compute_session(ts, timezone_name="Europe/London")
    assert s is not None
    assert s.label == "london"
    assert s.local_hour == 10
    assert s.is_dst is False


def test_compute_session_london_summer_dst():
    # 10:00 UTC = 11:00 BST (summer DST) -> still London session by local hour
    ts = datetime(2026, 7, 15, 10, 0, tzinfo=UTC)
    s = compute_session(ts, timezone_name="Europe/London")
    assert s is not None
    assert s.label == "london"
    assert s.local_hour == 11
    assert s.is_dst is True


def test_compute_session_ny():
    # 17:00 UTC = 12:00 EST (Nov, UTC-5) -> local hour 12 = "ny"
    ts = datetime(2026, 11, 26, 17, 0, tzinfo=UTC)
    s = compute_session(ts, timezone_name="America/New_York")
    assert s is not None
    assert s.label == "ny"
    assert s.local_hour == 12


def test_compute_session_none():
    assert compute_session(None) is None


# ---------------------------------------------------------------------------
# Data quality validation
# ---------------------------------------------------------------------------


def test_validate_frame_quality_clean():
    df = _make_df()
    # Last bar is at 16:15 UTC; now must be after it to avoid clock skew.
    now = datetime(2026, 1, 5, 17, 0, tzinfo=UTC)
    q = validate_frame_quality("M15", df, now=now)
    assert q.ok
    assert q.bars_checked == 30


def test_validate_frame_quality_nan():
    df = _make_df()
    df.iloc[5, df.columns.get_loc("close")] = float("nan")
    now = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
    q = validate_frame_quality("M15", df, now=now)
    assert not q.nan_ok
    assert not q.ok
    assert any("NaN" in r for r in q.reasons)


def test_validate_frame_quality_bad_ohlc():
    df = _make_df()
    df.loc[df.index[10], "high"] = df.loc[df.index[10], "low"] - 1.0  # high < low
    now = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
    q = validate_frame_quality("M15", df, now=now)
    assert not q.ohlc_ok
    assert not q.ok


def test_validate_frame_quality_duplicate_timestamps():
    df = _make_df()
    df = pd.concat([df, df.iloc[[0]]])  # duplicate first timestamp
    now = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
    q = validate_frame_quality("M15", df, now=now)
    assert not q.duplicate_ok
    assert not q.ok


def test_validate_frame_quality_clock_skew():
    df = _make_df()
    # Last bar in the future relative to evaluation time
    future_bar = pd.DataFrame(
        {
            "open": [105.0],
            "high": [105.10],
            "low": [104.90],
            "close": [105.05],
            "volume": [1000.0],
        },
        index=[df.index[-1] + pd.Timedelta(minutes=2)],
    )
    df = pd.concat([df, future_bar])
    # now is BEFORE the last bar -> clock skew
    now = datetime(2026, 1, 5, 16, 0, tzinfo=UTC)
    q = validate_frame_quality("M15", df, now=now)
    assert not q.clock_skew_ok
    assert not q.ok


def test_validate_frame_quality_empty():
    q = validate_frame_quality("M15", None, now=datetime(2026, 1, 5, 10, 0, tzinfo=UTC))
    assert not q.ok
    assert q.bars_checked == 0


# ---------------------------------------------------------------------------
# Swing confirmation (causal)
# ---------------------------------------------------------------------------


def test_confirm_swing_point_requires_right_side_bars():
    df = _make_df(n=40)
    # Swing at index 15 needs lookback bars on both sides.
    # With lookback=5, needs index+5 <= current_position.
    assert confirm_swing_point(df, index=15, lookback=5, current_position=20) is True
    # Not yet confirmed: not enough bars to the right
    assert confirm_swing_point(df, index=15, lookback=5, current_position=19) is False
    # Too close to start
    assert confirm_swing_point(df, index=2, lookback=5, current_position=20) is False


# ---------------------------------------------------------------------------
# MarketSnapshot -> CausalSnapshot conversion
# ---------------------------------------------------------------------------


def test_market_snapshot_to_causal():
    df = _make_df()
    snap = MarketSnapshot(symbol="GBPUSD", frames={"M15": df}, built_at=datetime(2026, 11, 26, 9, 0, tzinfo=UTC))
    snap.as_of = datetime(2026, 11, 26, 10, 0, tzinfo=UTC)
    causal = snap.to_causal_snapshot(trigger_timeframe="M15", mode="backtest")
    assert causal.snapshot_id == snap.snapshot_id
    assert causal.symbol == "GBPUSD"
    assert causal.trigger_timeframe == "M15"
    assert causal.mode == "backtest"
    assert "M15" in causal.available_timeframes
    assert causal.data_quality.ok


def test_market_snapshot_to_causal_quality_fail():
    df = _make_df()
    df.loc[df.index[5], "high"] = df.loc[df.index[5], "low"] - 1.0
    snap = MarketSnapshot(symbol="GBPUSD", frames={"M15": df})
    causal = snap.to_causal_snapshot(trigger_timeframe="M15")
    assert not causal.data_quality.ok
    assert not causal.data_quality.ohlc_ok

"""Shared calculations for read-only Forex observation scripts."""

from __future__ import annotations

import pandas as pd


def atr_from_frame(frame: pd.DataFrame, period: int = 14) -> float:
    """Return a causal ATR using the previous close for true range."""
    previous_close = frame["close"].shift(1)
    true_range = pd.concat(
        [
            (frame["high"] - frame["low"]).abs(),
            (frame["high"] - previous_close).abs(),
            (frame["low"] - previous_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return float(true_range.rolling(period, min_periods=period).mean().iloc[-1])

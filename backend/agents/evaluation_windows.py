"""Time-aligned evaluation windows for walk-forward / holdout splits.

Splits are defined by integer positions on the finest (primary) timeframe of
the reference symbol. Every frame is then cut by TIME: the primary frame to the
window, the other timeframes to their history up to the window end (agent
context; the driver's closed-bar rule keeps it causal). Cutting every frame by
the same integer positions would pair different periods across timeframes and
symbols.
"""

from __future__ import annotations

from typing import Iterable, Mapping

import pandas as pd

from backend.core.timeframes import TIMEFRAME_MINUTES

Frames = Mapping[str, Mapping[str, pd.DataFrame]]


def finest_timeframe(timeframes: Iterable[str], explicit: str | None = None) -> str:
    """The explicit primary timeframe, else the shortest one (never alphabetical: 'D1' < 'M15')."""
    if explicit:
        return str(explicit).upper()
    options = [str(tf).upper() for tf in timeframes]
    return min(options, key=lambda tf: TIMEFRAME_MINUTES.get(tf, 10**9)) if options else "M15"


def reference_frame(data: Frames, symbols: Iterable[str], primary_tf: str) -> pd.DataFrame:
    for symbol in symbols:
        frame = (data.get(symbol) or {}).get(primary_tf)
        if frame is not None and not frame.empty:
            return frame
    raise ValueError("No primary timeframe data available.")


def window_by_time(
    data: Frames, reference: pd.DataFrame, primary_tf: str, start_idx: int, end_idx: int
) -> dict[str, dict[str, pd.DataFrame]]:
    start_ts = reference.index[start_idx]
    end_ts = reference.index[min(end_idx, len(reference)) - 1]
    windowed: dict[str, dict[str, pd.DataFrame]] = {}
    for symbol, tf_map in data.items():
        frames: dict[str, pd.DataFrame] = {}
        for tf, df in tf_map.items():
            if df is None or df.empty:
                continue
            if str(tf).upper() == primary_tf:
                sliced = df[(df.index >= start_ts) & (df.index <= end_ts)]
            else:
                sliced = df[df.index <= end_ts]
            if not sliced.empty:
                frames[tf] = sliced
        if frames:
            windowed[symbol] = frames
    return windowed

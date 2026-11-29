"""Chronological data windows and single-arm replay for quantitative evaluation."""

from __future__ import annotations

import hashlib
from datetime import UTC, timedelta
from typing import Any, Mapping

import pandas as pd


def window_data(
    evaluator: Any,
    data: Mapping[str, Mapping[str, pd.DataFrame]],
    start_idx: int,
    end_idx: int,
    *,
    warmup_bars: int = 0,
    timeframe_minutes: Mapping[str, int],
) -> dict[str, dict[str, pd.DataFrame]]:
    """Slice all frames to the primary frame's common UTC interval."""
    primary_tf = min(evaluator.timeframes, key=lambda tf: timeframe_minutes.get(str(tf).upper(), 10**9))
    primary_df = next(
        (
            tf_map[primary_tf]
            for symbol, tf_map in data.items()
            if symbol in evaluator.symbols and primary_tf in tf_map and tf_map[primary_tf] is not None
        ),
        None,
    )
    if primary_df is None or primary_df.empty:
        raise ValueError(f"Primary timeframe {primary_tf} has no data.")
    if not isinstance(primary_df.index, pd.DatetimeIndex):
        raise ValueError("Primary timeframe requires a DatetimeIndex.")
    if start_idx < 0 or end_idx <= start_idx or end_idx > len(primary_df):
        raise ValueError("Invalid primary timeframe window offsets.")

    primary_utc = evaluator._utc_index(primary_df.index)
    start_time = primary_utc[start_idx]
    if end_idx < len(primary_utc):
        end_time = primary_utc[end_idx]
    else:
        minutes = timeframe_minutes.get(primary_tf)
        if minutes is None:
            raise ValueError(f"Unknown primary timeframe duration: {primary_tf}")
        end_time = pd.Timestamp(primary_utc[-1]) + timedelta(minutes=int(minutes))

    windowed: dict[str, dict[str, pd.DataFrame]] = {}
    for symbol, tf_map in data.items():
        tf_windowed: dict[str, pd.DataFrame] = {}
        for tf, df in tf_map.items():
            if df is None or df.empty:
                continue
            if not isinstance(df.index, pd.DatetimeIndex):
                raise ValueError(f"{symbol}/{tf} requires a DatetimeIndex.")
            utc_index = evaluator._utc_index(df.index)
            tf_minutes = timeframe_minutes.get(str(tf).upper())
            warmup_start = start_time if tf == primary_tf else utc_index[0]
            if warmup_bars and tf_minutes is not None:
                warmup_start = start_time - timedelta(minutes=int(tf_minutes) * int(warmup_bars))
            mask = (utc_index >= warmup_start) & (utc_index < end_time)
            sliced = df.loc[mask]
            if not sliced.empty:
                tf_windowed[tf] = sliced
        if tf_windowed:
            windowed[symbol] = tf_windowed
    return windowed


def evaluate_group(
    evaluator: Any,
    group: Any,
    data: Mapping[str, Mapping[str, pd.DataFrame]],
    train_start: int,
    train_end: int,
    test_start: int,
    test_end: int,
    *,
    timeframe_minutes: Mapping[str, int],
) -> dict[str, Any]:
    """Evaluate one ablation arm on one chronological train/test window."""
    train_data = evaluator._window_data(data, train_start, train_end)
    test_data = evaluator._window_data(data, test_start, test_end, warmup_bars=300)
    primary_tf = min(evaluator.timeframes, key=lambda tf: timeframe_minutes.get(str(tf).upper(), 10**9))
    primary_df = next(
        frames[primary_tf]
        for symbol, frames in data.items()
        if symbol in evaluator.symbols and primary_tf in frames
    )
    decision_start = evaluator._utc_index(primary_df.index)[test_start].to_pydatetime()
    if decision_start.tzinfo is not None:
        decision_start = decision_start.astimezone(UTC).replace(tzinfo=None)

    metrics = evaluator.pipeline_factory.run(
        group=group,
        train_data=train_data,
        test_data=test_data,
        symbols=evaluator.symbols,
        timeframes=evaluator.timeframes,
        config=evaluator.config,
        cost_model=evaluator.cost_model,
        starting_equity=evaluator.starting_equity,
        decision_start=decision_start,
    )
    metrics["group"] = group.group_id
    metrics["group_hash"] = hashlib.sha256("|".join(group.components).encode("utf-8")).hexdigest()[:8]
    metrics["components"] = list(group.components)
    metrics["shadow_only"] = group.shadow_only
    metrics["test_window"] = {"start": test_start, "end": test_end}
    return metrics

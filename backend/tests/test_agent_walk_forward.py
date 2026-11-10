from __future__ import annotations

from datetime import datetime

import pandas as pd
import pytest

from backend.agents.day_trader import DayTraderAgent
from backend.agents.scalper import ScalperAgent
from backend.agents.swing import SwingAgent
from backend.agents.walk_forward import (
    _resolve_signal,
    _walk_forward_windows,
    replay_agent_walk_forward,
)
from backend.domain.models import EngineConfig
from backend.tests.test_agents import (
    _day_trader_snapshot,
    _scalper_snapshot,
    _swing_snapshot,
)


def _tile_frame(frame: pd.DataFrame, repeats: int) -> pd.DataFrame:
    if repeats <= 1:
        return frame
    values = pd.concat([frame] * repeats, ignore_index=True)
    index = pd.date_range(
        start=frame.index[0],
        periods=len(values),
        freq=frame.index.freq or pd.infer_freq(frame.index),
        tz=frame.index.tz,
    )
    values.index = index
    return values


def _frames(snapshot, primary: str, repeats: int) -> dict[str, pd.DataFrame]:
    return {
        timeframe: _tile_frame(frame, repeats if timeframe == primary else 1)
        for timeframe, frame in snapshot.frames.items()
    }


def _scalper_walk_forward_frame() -> pd.DataFrame:
    """Repeat the sweep/rejection fixture with a target-reaching follow-through.

    The plain fixture ends on the trigger bar and the tiled flat bars never
    reach the proposal target, so it can test proposal generation but not
    outcome resolution. This variant keeps the same deterministic setup and
    adds three completed bars after each trigger.
    """

    base = _scalper_snapshot(valid=True).frames["M1"]
    rows: list[dict] = []
    for _ in range(10):
        rows.extend(base.iloc[:-1].to_dict("records"))
        rows.append(base.iloc[-1].to_dict())
        rows.append(
            {
                "open": 100.05,
                "high": 102.0,
                "low": 100.0,
                "close": 101.8,
                "volume": 40.0,
            }
        )
        rows.append(
            {
                "open": 101.8,
                "high": 101.9,
                "low": 101.0,
                "close": 101.2,
                "volume": 30.0,
            }
        )
        rows.append(
            {
                "open": 101.2,
                "high": 101.5,
                "low": 100.5,
                "close": 100.8,
                "volume": 20.0,
            }
        )
    index = pd.date_range(
        start=base.index[0],
        periods=len(rows),
        freq="1min",
        tz="UTC",
    )
    return pd.DataFrame(rows, index=index)


def test_walk_forward_windows_are_chronological_and_non_overlapping() -> None:
    windows = _walk_forward_windows(
        400,
        folds=3,
        min_train_bars=100,
        min_test_bars=30,
    )

    assert len(windows) == 3
    previous_test_end = 0
    for train_end, test_start, test_end in windows:
        assert train_end == test_start
        assert test_start >= previous_test_end
        assert test_end > test_start
        previous_test_end = test_end


def test_walk_forward_rejects_short_history() -> None:
    with pytest.raises(ValueError):
        _walk_forward_windows(
            120,
            folds=3,
            min_train_bars=100,
            min_test_bars=30,
        )


def test_walk_forward_same_bar_stop_wins_conservatively() -> None:
    frame = pd.DataFrame(
        {
            "open": [100.0, 100.0],
            "high": [100.0, 110.0],
            "low": [100.0, 90.0],
            "close": [100.0, 100.0],
            "volume": [1.0, 1.0],
        },
        index=pd.date_range("2026-01-05", periods=2, freq="1min", tz="UTC"),
    )

    trade, exit_position = _resolve_signal(
        agent="scalper",
        proposal_id="prop_same_bar",
        symbol="XAUUSD",
        timeframe="M1",
        direction="long",
        entry=100.0,
        stop_loss=95.0,
        take_profit=105.0,
        bar_timestamp=frame.index[0],
        frame=frame,
    )

    assert trade is not None
    assert exit_position == 1
    assert trade.exit_reason == "stop_loss"
    assert trade.pnl_r == -1.0


@pytest.mark.parametrize(
    ("agent", "snapshot_factory", "primary", "repeats"),
    [
        (ScalperAgent(), _scalper_snapshot, "M1", 10),
        (DayTraderAgent(), _day_trader_snapshot, "M15", 6),
        (SwingAgent(), _swing_snapshot, "H4", 3),
    ],
)
def test_walk_forward_is_reproducible_and_compares_to_baseline(
    agent,
    snapshot_factory,
    primary: str,
    repeats: int,
) -> None:
    snapshot = snapshot_factory(valid=True) if snapshot_factory is not _swing_snapshot else snapshot_factory()
    if snapshot_factory is _scalper_snapshot:
        frames = {"M1": _scalper_walk_forward_frame()}
    else:
        frames = _frames(snapshot, primary, repeats)
    config = EngineConfig(multi_agent_enabled=True)

    first = replay_agent_walk_forward(
        agent,
        snapshot.symbol,
        frames,
        config,
        primary_timeframe=primary,
        folds=2,
        step=1,
        spread_bps=1.0,
        min_train_bars=100,
        min_test_bars=30,
    )
    second = replay_agent_walk_forward(
        agent,
        snapshot.symbol,
        frames,
        config,
        primary_timeframe=primary,
        folds=2,
        step=1,
        spread_bps=1.0,
        min_train_bars=100,
        min_test_bars=30,
    )

    assert first.metrics == second.metrics
    assert first.baseline == second.baseline
    assert first.comparison == second.comparison
    assert [fold["test_start"] for fold in first.folds] == [
        fold["test_start"] for fold in second.folds
    ]
    assert len(first.folds) == 2
    assert first.snapshots_processed == sum(fold["test_bars"] for fold in first.folds)
    assert first.metrics["agent"] == agent.key
    assert first.baseline["agent"] == "baseline:sma_cross"
    assert "expectancy_r" in first.comparison
    assert first.proposals, f"{agent.key} produced no proposals in the walk-forward fixture"
    assert first.metrics["resolved"] > 0

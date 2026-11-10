from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable, Mapping

import pandas as pd

from backend.agents.base import BaseAgent
from backend.agents.performance import (
    AgentTradeResult,
    compute_agent_metrics,
)
from backend.agents.replay import replay_snapshot
from backend.agents.snapshot import MarketSnapshot
from backend.domain.agent_models import TradeProposal
from backend.domain.models import EngineConfig
from backend.strategies.registry import get_strategy

DEFAULT_BASELINE_STRATEGY = "sma_cross"
DEFAULT_MIN_TRAIN_BARS = 100
DEFAULT_MIN_TEST_BARS = 30


@dataclass(frozen=True)
class SimulatedTrade:
    """One proposal or baseline signal resolved against later bars.

    ``pnl_r`` is gross R multiple: a stop is ``-1.0`` and a target is the
    proposal's reward/risk ratio. The simulation deliberately uses completed
    bars only and treats a same-bar stop/target touch as a stop (conservative).
    """

    agent: str
    proposal_id: str
    symbol: str
    timeframe: str
    direction: str
    entry: float
    stop_loss: float
    take_profit: float
    opened_at: datetime | None
    closed_at: datetime | None
    exit_reason: str
    pnl_r: float

    def as_trade_result(self) -> AgentTradeResult:
        return AgentTradeResult(
            agent=self.agent,
            pnl_r=self.pnl_r,
            opened_at=self.opened_at,
            closed_at=self.closed_at,
            win=self.pnl_r > 0,
        )


@dataclass
class WalkForwardResult:
    symbol: str
    agent: str
    primary_timeframe: str
    baseline_strategy: str
    folds: list[dict[str, Any]] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    baseline: dict[str, Any] = field(default_factory=dict)
    comparison: dict[str, Any] = field(default_factory=dict)
    proposals: list[TradeProposal] = field(default_factory=list)
    trades: list[SimulatedTrade] = field(default_factory=list)
    baseline_trades: list[SimulatedTrade] = field(default_factory=list)
    snapshots_processed: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "agent": self.agent,
            "primary_timeframe": self.primary_timeframe,
            "baseline_strategy": self.baseline_strategy,
            "folds": self.folds,
            "metrics": self.metrics,
            "baseline": self.baseline,
            "comparison": self.comparison,
            "proposal_count": len(self.proposals),
            "resolved_trades": len(self.trades),
            "baseline_resolved_trades": len(self.baseline_trades),
            "snapshots_processed": self.snapshots_processed,
        }


def _walk_forward_windows(
    total_bars: int,
    *,
    folds: int,
    min_train_bars: int,
    min_test_bars: int,
) -> list[tuple[int, int, int]]:
    if folds < 2:
        raise ValueError("Walk-forward requires at least two folds.")
    if min_train_bars < 1 or min_test_bars < 1:
        raise ValueError("Walk-forward minimum sample sizes must be positive.")
    initial_train = max(min_train_bars, total_bars // 2)
    remaining = total_bars - initial_train
    test_size = remaining // folds
    if test_size < min_test_bars:
        required = min_train_bars + folds * min_test_bars
        raise ValueError(
            f"Walk-forward requires at least {required} bars for {folds} folds; "
            f"received {total_bars}."
        )
    windows: list[tuple[int, int, int]] = []
    for fold_index in range(folds):
        train_end = initial_train + fold_index * test_size
        test_start = train_end
        test_end = total_bars if fold_index == folds - 1 else test_start + test_size
        if test_end - test_start < min_test_bars:
            raise ValueError("Walk-forward produced a test fold below the minimum sample size.")
        windows.append((train_end, test_start, test_end))
    return windows


def _timestamp(value: Any) -> pd.Timestamp:
    timestamp = pd.Timestamp(value)
    if timestamp.tzinfo is None:
        timestamp = timestamp.tz_localize("UTC")
    return timestamp


def _align_timestamp(value: Any, index: pd.Index) -> pd.Timestamp:
    timestamp = _timestamp(value)
    if isinstance(index, pd.DatetimeIndex):
        if index.tz is None and timestamp.tzinfo is not None:
            return timestamp.tz_convert(None)
        if index.tz is not None and timestamp.tzinfo is None:
            return timestamp.tz_localize(index.tz)
    return timestamp


def _resolve_signal(
    *,
    agent: str,
    proposal_id: str,
    symbol: str,
    timeframe: str,
    direction: str,
    entry: float,
    stop_loss: float,
    take_profit: float,
    bar_timestamp: Any,
    frame: pd.DataFrame,
) -> tuple[SimulatedTrade | None, int | None]:
    """Resolve one signal against strictly later completed bars.

    Returns ``(trade, exit_position)`` or ``(None, None)`` when the signal is
    malformed or still open at the end of the supplied frame.
    """

    if frame is None or frame.empty or bar_timestamp is None:
        return None, None
    risk = abs(float(entry) - float(stop_loss))
    reward = abs(float(take_profit) - float(entry))
    if risk <= 0 or reward <= 0:
        return None, None
    rr = reward / risk
    timestamp = _align_timestamp(bar_timestamp, frame.index)
    position = int(frame.index.searchsorted(timestamp, side="right"))
    if position >= len(frame):
        return None, None

    for cursor in range(position, len(frame)):
        row = frame.iloc[cursor]
        high = float(row["high"])
        low = float(row["low"])
        if direction == "long":
            stop_hit = low <= float(stop_loss)
            target_hit = high >= float(take_profit)
        else:
            stop_hit = high >= float(stop_loss)
            target_hit = low <= float(take_profit)
        if stop_hit:
            pnl_r = -1.0
            exit_reason = "stop_loss"
        elif target_hit:
            pnl_r = rr
            exit_reason = "take_profit"
        else:
            continue
        closed_at = frame.index[cursor].to_pydatetime()
        return (
            SimulatedTrade(
                agent=agent,
                proposal_id=proposal_id,
                symbol=symbol,
                timeframe=timeframe,
                direction=direction,
                entry=float(entry),
                stop_loss=float(stop_loss),
                take_profit=float(take_profit),
                opened_at=timestamp.to_pydatetime(),
                closed_at=closed_at,
                exit_reason=exit_reason,
                pnl_r=pnl_r,
            ),
            cursor,
        )
    return None, None


def _trade_metrics(
    trades: Iterable[SimulatedTrade],
    *,
    agent: str,
    proposals: int,
    unresolved: int,
) -> dict[str, Any]:
    trade_list = list(trades)
    metrics = compute_agent_metrics(
        (trade.as_trade_result() for trade in trade_list),
        agent=agent,
    )
    payload = metrics.to_dict()
    payload.update(
        {
            "proposals": proposals,
            "resolved": len(trade_list),
            "unresolved": unresolved,
            "trade_rate": (len(trade_list) / proposals) if proposals else 0.0,
        }
    )
    return payload


def _collect_proposals(
    *,
    agent: BaseAgent,
    symbol: str,
    frames: Mapping[str, pd.DataFrame],
    config: EngineConfig,
    primary: pd.DataFrame,
    test_start: int,
    test_end: int,
    step: int,
    lookback: int,
    spread_bps: float | None,
) -> tuple[list[TradeProposal], int]:
    proposals_by_id: dict[str, TradeProposal] = {}
    processed = 0
    for cursor in range(test_start, test_end, max(1, step)):
        cutoff = primary.index[cursor]
        windows: dict[str, pd.DataFrame] = {}
        for timeframe, frame in frames.items():
            if frame is None or frame.empty:
                continue
            window = frame.loc[:cutoff].tail(lookback)
            if not window.empty:
                windows[timeframe] = window
        if not windows:
            continue
        snapshot = MarketSnapshot(symbol=symbol, frames=windows)
        now = cutoff.to_pydatetime() if isinstance(cutoff, pd.Timestamp) else None
        result = replay_snapshot(
            snapshot,
            config,
            spread_bps=spread_bps,
            now=now,
            agents=(agent,),
        )
        processed += 1
        for proposal in result.proposals:
            proposals_by_id.setdefault(proposal.proposal_id, proposal)
    return list(proposals_by_id.values()), processed


def _baseline_trades(
    *,
    symbol: str,
    primary: pd.DataFrame,
    primary_timeframe: str,
    test_start: int,
    test_end: int,
    strategy_key: str,
    strategy_params: Mapping[str, Any] | None,
) -> tuple[list[SimulatedTrade], int]:
    strategy = get_strategy(strategy_key)
    params = dict(strategy_params or {})
    trades: list[SimulatedTrade] = []
    unresolved = 0
    cursor = test_start
    while cursor < test_end:
        history = primary.iloc[: cursor + 1]
        analysis = strategy.analyze(
            history,
            symbol,
            primary_timeframe,
            params,
        )
        if (
            analysis.signal not in {"long", "short"}
            or analysis.entry_price is None
            or analysis.stop_loss is None
            or analysis.take_profit is None
        ):
            cursor += 1
            continue
        trade, exit_position = _resolve_signal(
            agent=f"baseline:{strategy_key}",
            proposal_id=f"baseline:{strategy_key}:{primary.index[cursor].isoformat()}",
            symbol=symbol,
            timeframe=primary_timeframe,
            direction=analysis.signal,
            entry=float(analysis.entry_price),
            stop_loss=float(analysis.stop_loss),
            take_profit=float(analysis.take_profit),
            bar_timestamp=primary.index[cursor],
            frame=primary,
        )
        if trade is None:
            unresolved += 1
            cursor += 1
            continue
        trades.append(trade)
        cursor = (exit_position + 1) if exit_position is not None else cursor + 1
    return trades, unresolved


def _comparison(
    agent_metrics: Mapping[str, Any],
    baseline_metrics: Mapping[str, Any],
) -> dict[str, Any]:
    keys = (
        "trades",
        "win_rate",
        "expectancy_r",
        "profit_factor",
        "max_drawdown_r",
        "gross_profit_r",
        "gross_loss_r",
        "resolved",
        "unresolved",
        "trade_rate",
    )
    deltas: dict[str, Any] = {}
    for key in keys:
        left = agent_metrics.get(key)
        right = baseline_metrics.get(key)
        if isinstance(left, (int, float)) and isinstance(right, (int, float)):
            deltas[key] = float(left) - float(right)
        else:
            deltas[key] = None
    return deltas


def replay_agent_walk_forward(
    agent: BaseAgent,
    symbol: str,
    frames: Mapping[str, pd.DataFrame],
    config: EngineConfig,
    *,
    primary_timeframe: str | None = None,
    folds: int = 3,
    step: int = 1,
    lookback: int = 300,
    spread_bps: float | None = 1.0,
    min_train_bars: int = DEFAULT_MIN_TRAIN_BARS,
    min_test_bars: int = DEFAULT_MIN_TEST_BARS,
    baseline_strategy: str = DEFAULT_BASELINE_STRATEGY,
    baseline_params: Mapping[str, Any] | None = None,
) -> WalkForwardResult:
    """Run one agent on expanding train windows and forward test folds.

    Each test fold is evaluated only from bars at or after ``test_start``.
    Signals are generated with the same ``replay_snapshot`` path used by the
    agents in production, then resolved against later completed bars. The
    baseline is the selected single-strategy implementation on the same primary
    timeframe and test windows, so the comparison is out-of-sample for both.
    """

    if not frames:
        raise ValueError("At least one timeframe is required for walk-forward replay.")
    primary_key = primary_timeframe or next(iter(frames))
    if primary_key not in frames:
        raise ValueError(f"Primary timeframe {primary_key} is not present in frames.")
    primary = frames[primary_key]
    if primary is None or primary.empty:
        raise ValueError("The primary walk-forward frame is empty.")
    if len(primary) < min_train_bars + folds * min_test_bars:
        raise ValueError("Not enough bars for the requested walk-forward folds.")

    windows = _walk_forward_windows(
        len(primary),
        folds=folds,
        min_train_bars=min_train_bars,
        min_test_bars=min_test_bars,
    )
    all_proposals: dict[str, TradeProposal] = {}
    all_trades: list[SimulatedTrade] = []
    all_baseline_trades: list[SimulatedTrade] = []
    fold_results: list[dict[str, Any]] = []
    snapshots_processed = 0

    for fold_number, (train_end, test_start, test_end) in enumerate(windows, start=1):
        agent.reset()
        proposals, processed = _collect_proposals(
            agent=agent,
            symbol=symbol,
            frames=frames,
            config=config,
            primary=primary,
            test_start=test_start,
            test_end=test_end,
            step=step,
            lookback=lookback,
            spread_bps=spread_bps,
        )
        snapshots_processed += processed
        fold_trades: list[SimulatedTrade] = []
        unresolved = 0
        for proposal in proposals:
            frame = frames.get(proposal.timeframe)
            trade, _ = _resolve_signal(
                agent=proposal.agent,
                proposal_id=proposal.proposal_id,
                symbol=proposal.symbol,
                timeframe=proposal.timeframe,
                direction=proposal.direction,
                entry=proposal.entry,
                stop_loss=proposal.stop_loss,
                take_profit=proposal.take_profit,
                bar_timestamp=proposal.bar_timestamp,
                frame=frame,
            )
            if trade is None:
                unresolved += 1
            else:
                fold_trades.append(trade)
        baseline_trades, baseline_unresolved = _baseline_trades(
            symbol=symbol,
            primary=primary,
            primary_timeframe=primary_key,
            test_start=test_start,
            test_end=test_end,
            strategy_key=baseline_strategy,
            strategy_params=baseline_params,
        )

        all_proposals.update({proposal.proposal_id: proposal for proposal in proposals})
        all_trades.extend(fold_trades)
        all_baseline_trades.extend(baseline_trades)

        fold_agent_metrics = _trade_metrics(
            fold_trades,
            agent=agent.key,
            proposals=len(proposals),
            unresolved=unresolved,
        )
        fold_baseline_metrics = _trade_metrics(
            baseline_trades,
            agent=f"baseline:{baseline_strategy}",
            proposals=len(baseline_trades) + baseline_unresolved,
            unresolved=baseline_unresolved,
        )
        fold_results.append(
            {
                "fold": fold_number,
                "train_bars": train_end,
                "test_bars": test_end - test_start,
                "train_start": _timestamp(primary.index[0]).isoformat(),
                "train_end": _timestamp(primary.index[train_end - 1]).isoformat(),
                "test_start": _timestamp(primary.index[test_start]).isoformat(),
                "test_end": _timestamp(primary.index[test_end - 1]).isoformat(),
                "agent": fold_agent_metrics,
                "baseline": fold_baseline_metrics,
                "comparison": _comparison(fold_agent_metrics, fold_baseline_metrics),
            }
        )

    metrics = _trade_metrics(
        all_trades,
        agent=agent.key,
        proposals=len(all_proposals),
        unresolved=sum(item["agent"]["unresolved"] for item in fold_results),
    )
    baseline = _trade_metrics(
        all_baseline_trades,
        agent=f"baseline:{baseline_strategy}",
        proposals=sum(item["baseline"]["proposals"] for item in fold_results),
        unresolved=sum(item["baseline"]["unresolved"] for item in fold_results),
    )
    return WalkForwardResult(
        symbol=symbol,
        agent=agent.key,
        primary_timeframe=primary_key,
        baseline_strategy=baseline_strategy,
        folds=fold_results,
        metrics=metrics,
        baseline=baseline,
        comparison=_comparison(metrics, baseline),
        proposals=list(all_proposals.values()),
        trades=all_trades,
        baseline_trades=all_baseline_trades,
        snapshots_processed=snapshots_processed,
    )

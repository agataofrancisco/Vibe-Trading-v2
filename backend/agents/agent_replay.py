"""The one way to replay the agent pipeline: kernel + driver (single-replay-kernel).

``GlobalReplayEngine`` supplies the global chronological event queue and
``ReplayPipelineDriver`` runs the runtime decision path (agents -> Jev ->
orchestrator -> Risk Gate) with causal snapshots, next-bar entry and costs.
Every evaluator and script builds its replay through :func:`run_agent_replay`.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

import pandas as pd

from backend.agents.base import BaseAgent
from backend.agents.global_replay import GlobalReplayEngine
from backend.agents.replay_pipeline import ReplayPipelineDriver, ReplayPipelineResult
from backend.agents.replay_state import CostModel
from backend.core.clock import ReplayClock
from backend.domain.models import EngineConfig
from backend.services.broker_reality import InstrumentReality


def run_agent_replay(
    data: Mapping[str, Mapping[str, pd.DataFrame]],
    *,
    config: EngineConfig,
    agents: Iterable[BaseAgent],
    cost_model: CostModel | None = None,
    starting_equity: float = 10.0,
    primary_timeframe: str | None = None,
    jev_mode: str = "deterministic",
    jev_client: Any = None,
    analyst_client: Any = None,
    jev_store: Any = None,
    lookback: int = 300,
    warmup_bars: int | None = None,
    clock: ReplayClock | None = None,
    instrument_realities: Mapping[str, InstrumentReality] | None = None,
    require_broker_reality: bool = False,
) -> ReplayPipelineResult:
    """``lookback``: bars per timeframe the agents see; ``warmup_bars``: primary bars
    consumed as history before the first decision (default ``lookback``)."""
    symbols = tuple(data)
    timeframes = tuple(sorted({tf for frames in data.values() for tf in frames}))
    engine = GlobalReplayEngine(
        symbols=symbols,
        timeframes=timeframes,
        config=config,
        cost_model=None,  # execution is simulated by the driver
        starting_equity=starting_equity,
        lookback_bars=lookback if warmup_bars is None else max(0, int(warmup_bars)),
        max_concurrent_positions=config.max_open_positions,
    )
    engine.load_data(data)
    driver = ReplayPipelineDriver(
        engine=engine,
        agents=list(agents),
        config=config,
        cost_model=cost_model,
        jev_mode=jev_mode,
        jev_client=jev_client,
        analyst_client=analyst_client,
        jev_store=jev_store,
        starting_equity=starting_equity,
        primary_timeframe=primary_timeframe,
        lookback=lookback,
        clock=clock,
        instrument_realities=dict(instrument_realities or {}),
        require_broker_reality=require_broker_reality,
    )
    return driver.run()


def closed_trade_dicts(result: ReplayPipelineResult) -> list[dict[str, Any]]:
    """Closed trades as ``{net_r, closed_at, ...}`` dicts (ledger / metrics input)."""
    return [
        {
            "symbol": t.symbol,
            "agent": t.agent,
            "net_r": float(t.net_r),
            "gross_r": float(t.gross_r),
            "cost_r": float(t.cost_r),
            "closed_at": t.closed_at.isoformat() if t.closed_at else None,
            "exit_reason": t.exit_reason,
            "unresolved": False,
        }
        for t in result.trades
        if t.closed_at is not None
    ]

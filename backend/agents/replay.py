from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable, Mapping

import pandas as pd

from backend.agents.base import AgentContext, BaseAgent
from backend.agents.day_trader import DayTraderAgent
from backend.agents.scalper import ScalperAgent
from backend.agents.snapshot import MarketSnapshot
from backend.agents.swing import SwingAgent
from backend.domain.agent_models import TradeProposal
from backend.domain.models import EngineConfig, utcnow_naive


@dataclass
class ReplayResult:
    symbol: str
    proposals: list[TradeProposal] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    snapshots_processed: int = 0


def default_agents() -> tuple[BaseAgent, ...]:
    return (ScalperAgent(), DayTraderAgent(), SwingAgent())


def _metrics(proposals: Iterable[TradeProposal], snapshots_processed: int) -> dict[str, Any]:
    proposal_list = list(proposals)
    by_agent: dict[str, int] = {}
    directions: dict[str, int] = {"long": 0, "short": 0}
    for proposal in proposal_list:
        by_agent[proposal.agent] = by_agent.get(proposal.agent, 0) + 1
        directions[proposal.direction] = directions.get(proposal.direction, 0) + 1

    qualities = [proposal.quality_score for proposal in proposal_list]
    confidences = [proposal.confidence for proposal in proposal_list]
    return {
        "proposal_count": len(proposal_list),
        "snapshots_processed": snapshots_processed,
        "by_agent": by_agent,
        "directions": directions,
        "average_quality": sum(qualities) / len(qualities) if qualities else 0.0,
        "average_confidence": sum(confidences) / len(confidences) if confidences else 0.0,
        "best_quality": max(qualities) if qualities else 0.0,
        "best_confidence": max(confidences) if confidences else 0.0,
    }


def replay_snapshot(
    snapshot: MarketSnapshot,
    config: EngineConfig,
    *,
    spread_bps: float | None = None,
    now: datetime | None = None,
    agents: Iterable[BaseAgent] | None = None,
) -> ReplayResult:
    agent_list = list(agents) if agents is not None else list(default_agents())
    context = AgentContext(
        symbol=snapshot.symbol,
        snapshot=snapshot,
        config=config,
        spread_bps=spread_bps,
        now=now or utcnow_naive(),
    )
    proposals: list[TradeProposal] = []
    for agent in agent_list:
        proposal = agent.propose(context)
        if proposal is not None:
            proposals.append(proposal)
    return ReplayResult(
        symbol=snapshot.symbol,
        proposals=proposals,
        metrics=_metrics(proposals, snapshots_processed=1),
        snapshots_processed=1,
    )


def replay_history(
    symbol: str,
    frames: Mapping[str, pd.DataFrame],
    config: EngineConfig,
    *,
    start_index: int | None = None,
    step: int = 1,
    lookback: int = 300,
    spread_bps: float | None = None,
    agents: Iterable[BaseAgent] | None = None,
) -> ReplayResult:
    """Replay every cursor of the first frame and aggregate unique proposals."""

    if not frames:
        raise ValueError("At least one timeframe is required for replay.")

    primary_timeframe = next(iter(frames))
    primary = frames[primary_timeframe]
    if primary is None or primary.empty:
        raise ValueError("The primary replay frame is empty.")

    first_index = start_index if start_index is not None else min(30, len(primary) - 1)
    first_index = max(0, min(first_index, len(primary) - 1))
    agent_list = list(agents) if agents is not None else list(default_agents())
    proposals_by_id: dict[str, TradeProposal] = {}
    processed = 0

    for cursor in range(first_index, len(primary), max(1, step)):
        cutoff = primary.index[cursor]
        windows: dict[str, pd.DataFrame] = {}
        for timeframe, frame in frames.items():
            if frame is None or frame.empty:
                continue
            window = frame.loc[:cutoff].tail(lookback)
            if not window.empty:
                windows[timeframe] = window
        snapshot = MarketSnapshot(symbol=symbol, frames=windows)
        now = cutoff.to_pydatetime() if isinstance(cutoff, pd.Timestamp) else utcnow_naive()
        result = replay_snapshot(
            snapshot,
            config,
            spread_bps=spread_bps,
            now=now,
            agents=agent_list,
        )
        processed += 1
        for proposal in result.proposals:
            proposals_by_id.setdefault(proposal.proposal_id, proposal)

    proposals = list(proposals_by_id.values())
    return ReplayResult(
        symbol=symbol,
        proposals=proposals,
        metrics=_metrics(proposals, snapshots_processed=processed),
        snapshots_processed=processed,
    )

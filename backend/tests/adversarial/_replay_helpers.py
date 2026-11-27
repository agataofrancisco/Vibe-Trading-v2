"""Helpers to drive the REAL replay driver with hand-built bars.

The scripted agent only replaces the *signal source* (it is not the component
under test); the GlobalReplayEngine, ReplayPipelineDriver, Jev, orchestrator
and Risk Gate are all real.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pandas as pd

from backend.agents.base import AgentContext, BaseAgent, build_proposal
from backend.agents.global_replay import GlobalReplayEngine
from backend.agents.pipeline_replay import CostModel
from backend.agents.replay_pipeline import ReplayPipelineDriver
from backend.domain.agent_models import AgentFeatures, TradeProposal

START = datetime(2026, 10, 28, 8, 0)  # London session, naive UTC


def make_frame(bars: list[tuple[float, float, float, float]], start: datetime = START) -> pd.DataFrame:
    """Build an M15 OHLCV frame from explicit (open, high, low, close) rows."""
    rows = [
        {
            "timestamp": start + timedelta(minutes=15 * i),
            "open": o,
            "high": h,
            "low": low,
            "close": c,
            "volume": 100.0,
        }
        for i, (o, h, low, c) in enumerate(bars)
    ]
    return pd.DataFrame(rows).set_index("timestamp")


class ScriptedAgent(BaseAgent):
    """Emits pre-defined proposals when a given bar has just closed."""

    key = "scalper"

    def __init__(self, script: dict[int, dict[str, Any]], frame: pd.DataFrame, *, fixed_id: str | None = None) -> None:
        super().__init__()
        self.script = script
        self.frame = frame
        self.fixed_id = fixed_id

    def analyze(self, context: AgentContext) -> TradeProposal | None:  # type: ignore[override]
        return self.propose(context)

    def propose(self, context: AgentContext) -> TradeProposal | None:  # type: ignore[override]
        frame = context.snapshot.frames.get("M15")
        if frame is None or frame.empty:
            return None
        idx = self.frame.index.get_loc(frame.index[-1])
        spec = self.script.get(int(idx))
        if spec is None:
            return None
        proposal = build_proposal(
            agent="scalper",
            symbol=context.symbol,
            timeframe="M15",
            direction=spec["direction"],
            entry=spec["entry"],
            stop_loss=spec["stop"],
            take_profit=spec["target"],
            confidence=0.9,
            quality_score=90.0,
            features=AgentFeatures(),
            bar_timestamp=frame.index[-1].to_pydatetime(),
            strategy_id="scripted",
            strategy_version="1.0.0",
        )
        if self.fixed_id:
            proposal.proposal_id = self.fixed_id
        return proposal


def run_driver(frame: pd.DataFrame, agent: BaseAgent, config, *, cost: bool = False):
    engine = GlobalReplayEngine(
        symbols=("XAUUSD",),
        timeframes=("M15",),
        config=config,
        cost_model=None,
        starting_equity=10.0,
        lookback_bars=1,
        max_concurrent_positions=config.max_open_positions,
    )
    engine.load_data({"XAUUSD": {"M15": frame}})
    driver = ReplayPipelineDriver(
        engine=engine,
        agents=[agent],
        config=config,
        cost_model=CostModel(spread_bps=1.0, commission_bps=0.5, slippage_bps=0.5) if cost else None,
        jev_mode="deterministic",
        starting_equity=10.0,
        primary_timeframe="M15",
        lookback=50,
    )
    return driver.run()
